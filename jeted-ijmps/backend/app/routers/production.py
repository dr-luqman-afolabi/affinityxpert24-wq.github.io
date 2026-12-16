"""B6 production and publication: galleys, proofs, scheduling, publishing, issues, DOI settings and Crossref deposits.

Copyediting stays human: nothing here edits a manuscript. What is automated is the mechanical follow-up the policy allows —
production starts after acceptance (B3), and an approved, current galley is published into the open issue when the journal's
`autoPublish` is on. The author's approval is of ONE exact file; uploading a newer galley voids it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import Connection, text

from app import audit, publication
from app.config import Settings
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, get_settings_dep, require, require_any
from app.errors import Problem
from app.filepipeline import finalise_file, register_upload
from app.files import FileRejected, inspect_upload, safe_display_name
from app.policy import Policy
from app.pubmeta import crossref
from app.routers.editorial import _acting_role, _expect_state, _tell_author
from app.routers.manuscripts import MsId, _load, _Row, _visibility
from app.workflow import notify_role, notify_user, transition

log = logging.getLogger("jeted.production")
router = APIRouter(tags=["production"])
Conn = Annotated[Connection, Depends(get_conn)]
PRODUCTION_STATES = ("ACCEPTED", "IN_PRODUCTION", "PROOFING", "SCHEDULED")
GalleyKind = Literal["galley_pdf", "galley_xml"]


# ------------------------------------------------------------------ access
def _production_manuscript(conn: Connection, ctx: Ctx, policy: Policy, ms_id: uuid.UUID, *, lock: bool = True) -> Any:
    """A manuscript in the production phase that the caller may work on: its handling editor, an editor-in-chief, or production
    staff. Never its own submitter or a listed author (they would be approving their own paper)."""
    row = conn.execute(
        text(
            "SELECT m.*, m.state::text AS state_s FROM manuscripts m WHERE m.id = :m AND m.journal_id = :j"
            + (" FOR UPDATE" if lock else "")
        ),
        {"m": ms_id, "j": ctx.journal.id},
    ).first()
    if row is None or row.submitter_id == ctx.user_id:
        raise Problem(404, "not_found", "Manuscript not found.")
    staff = _visibility(ctx, policy, _Row(row)) == "staff"
    if not (staff or "production" in ctx.roles):
        raise Problem(404, "not_found", "Manuscript not found.")
    clash = conn.execute(
        text(
            "SELECT 1 FROM manuscript_authors a WHERE a.manuscript_id = :m AND "
            "(lower(a.email) = lower(:e) OR (a.orcid IS NOT NULL AND a.orcid = (SELECT orcid FROM users WHERE id = :u))) LIMIT 1"
        ),
        {"m": ms_id, "e": ctx.email, "u": ctx.user_id},
    ).first()
    if clash:
        raise Problem(
            409,
            "conflict_of_interest",
            "You are listed as an author of this manuscript and cannot act on it editorially.",
        )
    return row


def _record(conn: Connection, ms_id: uuid.UUID) -> Any:
    r = conn.execute(text("SELECT * FROM production_records WHERE manuscript_id = :m"), {"m": ms_id}).first()
    if r is None:
        raise Problem(409, "not_in_production", "Production has not started for this manuscript.")
    return r


def _newest_galley(conn: Connection, ms_id: uuid.UUID, kind: str = "galley_pdf") -> Any | None:
    return conn.execute(
        text(
            "SELECT id, version, scan::text AS scan FROM manuscript_files WHERE manuscript_id = :m AND kind = CAST(:k AS file_kind) "
            "ORDER BY version DESC LIMIT 1"
        ),
        {"m": ms_id, "k": kind},
    ).first()


def _acting(ctx: Ctx, policy: Policy, frm: str, to: str) -> str:
    return _acting_role(policy, ctx, frm, to)


def _actor_label(ctx: Ctx) -> str:
    return "admin" if "admin" in ctx.roles else min(ctx.roles, default="unknown")


# ------------------------------------------------------------------ status
@router.get("/manuscripts/{id}/production")
def production_status(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "production")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Staff see every galley; the author sees only the proofs they were asked to approve."""
    owner = conn.execute(
        text("SELECT 1 FROM manuscripts WHERE id = :m AND journal_id = :j AND submitter_id = :u"),
        {"m": ms_id, "j": ctx.journal.id, "u": ctx.user_id},
    ).first()
    if owner:
        row, view = _load(conn, ctx, policy, ms_id)
    else:
        row, view = _production_manuscript(conn, ctx, policy, ms_id, lock=False), "staff"
    if row.state_s not in (*PRODUCTION_STATES, "PUBLISHED"):
        raise Problem(404, "not_found", "Manuscript not found.")
    rec = conn.execute(text("SELECT * FROM production_records WHERE manuscript_id = :m"), {"m": ms_id}).first()
    files = conn.execute(
        text(
            "SELECT id, kind::text AS kind, version, original_name, size_bytes, scan::text AS scan, uploaded_at "
            "FROM manuscript_files WHERE manuscript_id = :m AND kind IN ('galley_pdf', 'galley_xml') ORDER BY kind, version"
        ),
        {"m": ms_id},
    ).all()
    if view == "owner":
        files = [f for f in files if rec is not None and f.id == rec.proofs_file_id]
    return {
        "state": row.state_s,
        "started_at": rec.started_at if rec else None,
        "proofs_sent_at": rec.proofs_sent_at if rec else None,
        "proofs_file_id": str(rec.proofs_file_id) if rec and rec.proofs_file_id else None,
        "approved_at": rec.approved_at if rec else None,
        "galleys": [
            {
                "id": str(f.id),
                "kind": f.kind,
                "version": f.version,
                "name": f.original_name,
                "size_bytes": f.size_bytes,
                "scan": f.scan,
                "uploaded_at": f.uploaded_at,
            }
            for f in files
        ],
    }


# ------------------------------------------------------------------ galley upload
@router.post("/manuscripts/{id}/galleys", status_code=201)
async def upload_galley(
    request: Request,
    ms_id: MsId,
    kind: GalleyKind,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    conn: Conn,
    ctx: Ctx = Depends(require("production")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Raw-body upload of the typeset PDF (and optionally the JATS XML). Same scanning rules as every other file."""

    def check() -> None:
        row = _production_manuscript(conn, ctx, policy, ms_id, lock=False)
        _expect_state(row, "IN_PRODUCTION", "PROOFING")
        conn.commit()

    await run_in_threadpool(check)
    limit = policy.max_file_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise Problem(413, "too_large", f"Files may be at most {policy.max_file_mb} MB.")
    display = safe_display_name(filename)
    storage, scanner = request.app.state.storage, request.app.state.scanner
    settings = get_settings_dep(request)
    with tempfile.TemporaryDirectory(prefix="jeted-galley-") as d:
        tmp = Path(d) / "upload"
        h, size = hashlib.sha256(), 0
        with tmp.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise Problem(413, "too_large", f"Files may be at most {policy.max_file_mb} MB.")
                h.update(chunk)
                out.write(chunk)
        try:
            info = await run_in_threadpool(
                inspect_upload, tmp, display, kind, policy.allowed_ext, settings.max_zip_uncompressed_mb
            )
        except FileRejected as exc:
            raise Problem(422, exc.code, exc.message) from exc

        def phase1() -> dict[str, Any]:
            locked = _production_manuscript(conn, ctx, policy, ms_id)
            _expect_state(locked, "IN_PRODUCTION", "PROOFING")
            res = register_upload(
                conn,
                storage,
                manuscript_id=ms_id,
                round_=int(locked.round),
                journal_id=ctx.journal.id,
                user_id=ctx.user_id,
                kind=kind,
                display_name=display,
                tmp_path=tmp,
                sha256=h.hexdigest(),
                size=size,
                info=info,
                ip=client_ip(request),
                actor_role=_actor_label(ctx),
            )
            conn.commit()
            return res

        res = await run_in_threadpool(phase1)

    def phase2() -> str:
        try:
            status = finalise_file(conn, storage, scanner, file_id=res["id"], journal_id=ctx.journal.id)
            conn.commit()
            return status
        except Exception:
            conn.rollback()
            log.exception("scan/finalise failed for galley %s", res["id"])
            return "pending"

    status = await run_in_threadpool(phase2)
    if status == "infected":
        raise Problem(
            422, "file_infected", "The virus scanner rejected this file; it was deleted.", file_id=str(res["id"])
        )
    return {
        "id": str(res["id"]),
        "kind": kind,
        "version": res["version"],
        "scan": status,
        "size_bytes": size,
        "sha256": h.hexdigest(),
    }


# ------------------------------------------------------------------ production steps
@router.post("/manuscripts/{id}/production/{step}")
def production_step(
    request: Request,
    ms_id: MsId,
    step: Literal["start", "proof", "schedule"],
    conn: Conn,
    ctx: Ctx = Depends(require("production")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row = _production_manuscript(conn, ctx, policy, ms_id)
    ip = client_ip(request)

    def move(frm: str, to: str, note: str) -> None:
        transition(
            conn,
            policy,
            manuscript_id=ms_id,
            to_state=to,
            actor_role=_acting(ctx, policy, frm, to),
            actor_id=ctx.user_id,
            journal_id=ctx.journal.id,
            note=note,
            ip=ip,
        )

    if step == "start":
        _expect_state(row, "ACCEPTED")
        move("ACCEPTED", "IN_PRODUCTION", "Production started")
        state = "IN_PRODUCTION"
    elif step == "proof":
        _expect_state(row, "IN_PRODUCTION", "PROOFING")
        galley = _newest_galley(conn, ms_id)
        if galley is None:
            raise Problem(409, "galley_required", "Upload the galley PDF first.")
        if galley.scan != "clean":
            raise Problem(
                409,
                "galley_not_ready",
                f"The newest galley is '{galley.scan}'. Wait for the virus scan to pass, or upload a clean file.",
            )
        _record(conn, ms_id)
        conn.execute(
            text(
                "UPDATE production_records SET proofs_file_id = :f, proofs_sent_at = now(), "
                "approved_at = NULL, approved_by = NULL, approved_file_id = NULL WHERE manuscript_id = :m"
            ),
            {"f": galley.id, "m": ms_id},
        )
        if row.state_s == "IN_PRODUCTION":
            move("IN_PRODUCTION", "PROOFING", "Copyedit complete; proofs sent to the author")
        else:
            audit.record(
                conn,
                action="proofs.resend",
                entity=f"manuscript:{ms_id}",
                actor_id=ctx.user_id,
                actor_role=_actor_label(ctx),
                journal_id=ctx.journal.id,
                detail={"galley": str(galley.id), "version": galley.version},
                ip=ip,
            )
        _tell_author(
            conn,
            row,
            f"Proofs ready — {row.tracking_no}",
            "Your proofs are ready. Please sign in, read them carefully and approve them (or message the editor).",
            "proofs_ready",
        )
        state = "PROOFING"
    else:
        _expect_state(row, "PROOFING")
        rec = _record(conn, ms_id)
        if rec.approved_at is None:
            raise Problem(409, "proofs_not_approved", "The author has not approved the proofs yet.")
        newest = _newest_galley(conn, ms_id)
        if newest is None or newest.id != rec.approved_file_id:
            raise Problem(
                409, "stale_proofs", "A newer galley exists than the one the author approved; send proofs again."
            )
        move("PROOFING", "SCHEDULED", "Scheduled for publication")
        state = "SCHEDULED"
    conn.commit()
    return {"id": str(ms_id), "state": state}


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    galley_file_id: uuid.UUID


@router.post("/manuscripts/{id}/proofs/approve")
def approve_proofs(
    request: Request,
    ms_id: MsId,
    body: ApproveIn,
    conn: Conn,
    ctx: Ctx = Depends(require("proof.approve")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    row, view = _load(conn, ctx, policy, ms_id, lock=True)
    if view != "owner":
        raise Problem(404, "not_found", "Manuscript not found.")
    _expect_state(row, "PROOFING")
    rec = _record(conn, ms_id)
    newest = _newest_galley(conn, ms_id)
    if (
        rec.proofs_file_id is None
        or body.galley_file_id != rec.proofs_file_id
        or newest is None
        or newest.id != rec.proofs_file_id
    ):
        raise Problem(
            409,
            "stale_proofs",
            "These are not the current proofs. Reload and review the latest version.",
            current=str(rec.proofs_file_id) if rec.proofs_file_id else None,
        )
    conn.execute(
        text(
            "UPDATE production_records SET approved_at = now(), approved_by = :u, approved_file_id = :f WHERE manuscript_id = :m"
        ),
        {"u": ctx.user_id, "f": body.galley_file_id, "m": ms_id},
    )
    audit.record(
        conn,
        action="proof.approve",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="author",
        journal_id=ctx.journal.id,
        detail={"galley": str(body.galley_file_id)},
        ip=client_ip(request),
    )
    handler = row.handling_editor_id
    msg = f"The author approved the proofs of {row.tracking_no}."
    notify_user(conn, handler, msg) if handler else notify_role(conn, ctx.journal.id, "eic", msg)
    published = publication.publish_ready(conn, policy, settings, ctx.journal.id, only=ms_id)
    state = conn.execute(text("SELECT state::text FROM manuscripts WHERE id = :m"), {"m": ms_id}).scalar_one()
    conn.commit()
    return {"id": str(ms_id), "state": state, "published": bool(published)}


class PublishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_id: uuid.UUID


@router.post("/manuscripts/{id}/publish")
def publish(
    request: Request,
    ms_id: MsId,
    body: PublishIn,
    conn: Conn,
    ctx: Ctx = Depends(require("publish")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    row = _production_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "SCHEDULED")
    res = publication.publish_manuscript(
        conn,
        policy,
        settings,
        ms_id=ms_id,
        issue_id=body.issue_id,
        journal_id=ctx.journal.id,
        actor_role=_acting(ctx, policy, "SCHEDULED", "PUBLISHED"),
        actor_id=ctx.user_id,
        note="Published",
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(ms_id), "state": "PUBLISHED", **res}


# ------------------------------------------------------------------ issues
class IssueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    volume: int = Field(ge=1, le=999)
    number: int = Field(ge=1, le=999)
    year: int = Field(ge=2000, le=2200)


def _issue_json(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "volume": r.volume,
        "number": r.number,
        "year": r.year,
        "label": publication.issue_label(r.volume, r.number, r.year),
        "status": r.status,
        "published_at": r.published_at,
        "articles": r.articles,
    }


@router.get("/issues")
def list_issues(conn: Conn, ctx: Ctx = Depends(require_any("production", "publish"))) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT i.*, (SELECT count(*) FROM articles a WHERE a.issue_id = i.id) AS articles FROM issues i "
            "WHERE i.journal_id = :j ORDER BY i.year DESC, i.volume DESC, i.number DESC"
        ),
        {"j": ctx.journal.id},
    ).all()
    return {"items": [_issue_json(r) for r in rows]}


@router.post("/issues", status_code=201)
def create_issue(
    request: Request,
    body: IssueIn,
    conn: Conn,
    ctx: Ctx = Depends(require("publish")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    if conn.execute(
        text("SELECT 1 FROM issues WHERE journal_id = :j AND volume = :v AND number = :n"),
        {"j": ctx.journal.id, "v": body.volume, "n": body.number},
    ).first():
        raise Problem(409, "issue_exists", "That volume and number already exist.")
    iid = conn.execute(
        text("INSERT INTO issues (journal_id, volume, number, year) VALUES (:j, :v, :n, :y) RETURNING id"),
        {"j": ctx.journal.id, "v": body.volume, "n": body.number, "y": body.year},
    ).scalar_one()
    audit.record(
        conn,
        action="issue.create",
        entity=f"issue:{iid}",
        actor_id=ctx.user_id,
        actor_role=_actor_label(ctx),
        journal_id=ctx.journal.id,
        detail=body.model_dump(),
        ip=client_ip(request),
    )
    published = publication.publish_ready(
        conn, policy, settings, ctx.journal.id
    )  # articles that were waiting for an issue
    conn.commit()
    return {
        "id": str(iid),
        "label": publication.issue_label(body.volume, body.number, body.year),
        "auto_published": len(published),
    }


@router.post("/issues/{issue_id}/publish")
def publish_issue(
    request: Request, issue_id: uuid.UUID, conn: Conn, ctx: Ctx = Depends(require("publish"))
) -> dict[str, Any]:
    """Close the issue: it is announced as complete and takes no more articles."""
    i = conn.execute(
        text("SELECT id, volume, number, year, status FROM issues WHERE id = :i AND journal_id = :j FOR UPDATE"),
        {"i": issue_id, "j": ctx.journal.id},
    ).first()
    if i is None:
        raise Problem(404, "issue_not_found", "No such issue.")
    if i.status == "published":
        raise Problem(409, "issue_closed", "That issue is already published.")
    if not conn.execute(text("SELECT 1 FROM articles WHERE issue_id = :i LIMIT 1"), {"i": issue_id}).first():
        raise Problem(409, "issue_empty", "An issue without articles cannot be published.")
    conn.execute(text("UPDATE issues SET status = 'published', published_at = now() WHERE id = :i"), {"i": issue_id})
    audit.record(
        conn,
        action="issue.publish",
        entity=f"issue:{issue_id}",
        actor_id=ctx.user_id,
        actor_role=_actor_label(ctx),
        journal_id=ctx.journal.id,
        detail={"label": publication.issue_label(i.volume, i.number, i.year)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(issue_id), "status": "published"}


# ------------------------------------------------------------------ publication settings, DOIs
class PublicationSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doi_prefix: str | None = Field(
        None, description="Crossref DOI prefix, e.g. 10.12345; empty = DOIs 'pending' (decision D2)"
    )
    issn_online: str | None = None
    journal_title: str | None = Field(None, max_length=300)
    abbrev_title: str | None = Field(None, max_length=100)
    publisher: str | None = Field(None, max_length=200)
    depositor_name: str | None = Field(None, max_length=200)
    depositor_email: EmailStr | None = None
    license: Literal["CC-BY-4.0", "CC-BY-NC-4.0", "CC-BY-SA-4.0", "CC0-1.0"] = "CC-BY-4.0"

    @field_validator("doi_prefix")
    @classmethod
    def _prefix(cls, v: str | None) -> str | None:
        if v and not publication.DOI_PREFIX_RE.fullmatch(v):
            raise ValueError("a DOI prefix looks like 10.12345")
        return v or None

    @field_validator("issn_online")
    @classmethod
    def _issn(cls, v: str | None) -> str | None:
        if v and not crossref.issn_valid(v):
            raise ValueError("not a valid ISSN (format NNNN-NNNC with a correct check digit)")
        return v or None


@router.get("/admin/settings/publication")
def get_publication_settings(conn: Conn, ctx: Ctx = Depends(require("settings"))) -> dict[str, Any]:
    return publication.publication_settings(publication.journal_row(conn, ctx.journal.id))


@router.put("/admin/settings/publication")
def put_publication_settings(
    request: Request, body: PublicationSettingsIn, conn: Conn, ctx: Ctx = Depends(require("settings"))
) -> dict[str, Any]:
    if body.doi_prefix and not (body.issn_online and body.depositor_name and body.depositor_email):
        raise Problem(
            422,
            "deposit_details_missing",
            "With a DOI prefix, the electronic ISSN and the depositor name and e-mail are required.",
        )
    current = publication.publication_settings(publication.journal_row(conn, ctx.journal.id))
    if (
        current["doi_prefix"]
        and body.doi_prefix != current["doi_prefix"]
        and conn.execute(
            text("SELECT 1 FROM articles WHERE journal_id = :j AND doi IS NOT NULL LIMIT 1"), {"j": ctx.journal.id}
        ).first()
    ):
        raise Problem(
            409, "prefix_locked", "DOIs have already been issued under the current prefix; it cannot be changed here."
        )
    conn.execute(
        text(
            "UPDATE journals SET settings = jsonb_set(COALESCE(settings, '{}'::jsonb), '{publication}', CAST(:v AS jsonb)) WHERE id = :j"
        ),
        {"v": json.dumps(body.model_dump(mode="json", exclude_none=True)), "j": ctx.journal.id},
    )
    audit.record(
        conn,
        action="settings.publication",
        entity=f"journal:{ctx.journal.id}",
        actor_id=ctx.user_id,
        actor_role=_actor_label(ctx),
        journal_id=ctx.journal.id,
        detail={"doi_prefix": body.doi_prefix, "issn_online": body.issn_online, "license": body.license},
        ip=client_ip(request),
    )
    conn.commit()
    return publication.publication_settings(publication.journal_row(conn, ctx.journal.id))


@router.post("/admin/doi/assign-pending")
def assign_pending_dois(
    request: Request,
    conn: Conn,
    ctx: Ctx = Depends(require("settings")),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Once the journal has a DOI prefix, give DOIs (and queue Crossref deposits) to articles published while it was 'pending'."""
    if not publication.publication_settings(publication.journal_row(conn, ctx.journal.id))["doi_prefix"]:
        raise Problem(409, "doi_prefix_not_set", "Set the DOI prefix first (publication settings).")
    ids = [
        r[0]
        for r in conn.execute(
            text("SELECT id FROM articles WHERE journal_id = :j AND doi IS NULL ORDER BY published_at, id"),
            {"j": ctx.journal.id},
        )
    ]
    for aid in ids:
        publication.register_doi(conn, settings, aid)
    audit.record(
        conn,
        action="doi.assign_pending",
        entity=f"journal:{ctx.journal.id}",
        actor_id=ctx.user_id,
        actor_role=_actor_label(ctx),
        journal_id=ctx.journal.id,
        detail={"count": len(ids)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"assigned": len(ids)}


@router.get("/admin/doi-deposits")
def list_deposits(conn: Conn, ctx: Ctx = Depends(require("settings"))) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT d.id, d.article_id, a.doi, d.status, d.xml_sha256, d.at FROM doi_deposits d JOIN articles a ON a.id = d.article_id "
            "WHERE a.journal_id = :j ORDER BY d.id DESC LIMIT 200"
        ),
        {"j": ctx.journal.id},
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "article_id": str(r.article_id),
                "doi": r.doi,
                "status": r.status,
                "sha256": r.xml_sha256,
                "at": r.at,
            }
            for r in rows
        ]
    }


@router.get("/admin/doi-deposits/{deposit_id}/xml")
def deposit_xml(deposit_id: int, conn: Conn, ctx: Ctx = Depends(require("settings"))) -> Response:
    r = conn.execute(
        text(
            "SELECT d.deposit_xml FROM doi_deposits d JOIN articles a ON a.id = d.article_id WHERE d.id = :d AND a.journal_id = :j"
        ),
        {"d": deposit_id, "j": ctx.journal.id},
    ).first()
    if r is None:
        raise Problem(404, "not_found", "No such deposit.")
    return Response(
        r.deposit_xml,
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="crossref-{deposit_id}.xml"'},
    )
