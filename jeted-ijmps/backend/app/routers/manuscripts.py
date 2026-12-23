"""B2: drafts, authors, declarations, file upload/download, submission.

Visibility is decided in ONE place (`_visibility`); a manuscript the caller may not see answers 404 (never 403), so ids cannot be probed.
"""

from __future__ import annotations

import hashlib
import logging
import re
import tempfile
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import Connection, text

from app import audit, techcheck
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, get_settings_dep, require, require_any
from app.errors import Problem
from app.filepipeline import finalise_file, register_upload
from app.files import FileRejected, inspect_upload, safe_display_name
from app.mailer import queue_email
from app.orcid import orcid_valid
from app.policy import Policy, get_policy
from app.ror import normalise as ror_normalise
from app.workflow import notify_role, transition

log = logging.getLogger("jeted.manuscripts")
router = APIRouter(tags=["manuscripts"])

# Subject areas offered on the submission form (mirrors the prototype's site/js/config.js; the journal owner can change this list).
SUBJECTS = (
    "Enterprise and entrepreneurship",
    "Technology and innovation",
    "Development economics",
    "Trade and regional integration",
    "Finance and financial inclusion",
    "Public policy and governance",
)
CREDIT_ROLES = frozenset(
    [
        "conceptualization",
        "data-curation",
        "formal-analysis",
        "funding-acquisition",
        "investigation",
        "methodology",
        "project-administration",
        "resources",
        "software",
        "supervision",
        "validation",
        "visualization",
        "writing-original-draft",
        "writing-review-editing",
    ]
)
UploadKind = Literal["manuscript", "titlepage", "cover", "dataset", "supplementary", "response"]
Conn = Annotated[Connection, Depends(get_conn)]
MsId = Annotated[uuid.UUID, PathParam(alias="id")]


# ------------------------------------------------------------------ visibility
def _can(ctx: Ctx, policy: Policy, permission: str) -> bool:
    return any(policy.can(r, permission) for r in ctx.roles)


def _visibility(ctx: Ctx, policy: Policy, row: Any) -> str | None:
    """'owner' | 'staff' | 'admin' | None (= not visible)."""
    if row.submitter_id == ctx.user_id:
        return "owner"
    if row.state == "DRAFT":
        return None  # nobody but the author ever sees a draft
    if _can(ctx, policy, "queue.view.all") or (
        _can(ctx, policy, "queue.view") and row.handling_editor_id == ctx.user_id
    ):
        return "staff"
    if _can(ctx, policy, "ms.metadata"):
        return "admin"
    return None


def _load(conn: Connection, ctx: Ctx, policy: Policy, ms_id: MsId, *, lock: bool = False) -> tuple[Any, str]:
    row = conn.execute(
        text(
            "SELECT m.*, m.state::text AS state_s FROM manuscripts m WHERE m.id = :m AND m.journal_id = :j"
            + (" FOR UPDATE" if lock else "")
        ),
        {"m": ms_id, "j": ctx.journal.id},
    ).first()
    if row is None:
        raise Problem(404, "not_found", "Manuscript not found.")
    view = _visibility(ctx, policy, _Row(row))
    if view is None:
        raise Problem(404, "not_found", "Manuscript not found.")
    return row, view


class _Row:
    """Row adaptor exposing `state` as text."""

    def __init__(self, row: Any) -> None:
        self.submitter_id, self.state, self.handling_editor_id = row.submitter_id, row.state_s, row.handling_editor_id


REVISION_STATES = ("MINOR_REVISION", "MAJOR_REVISION")


def _owned_draft(
    conn: Connection, ctx: Ctx, policy: Policy, ms_id: uuid.UUID, *, lock: bool = True, allow_revision: bool = False
) -> Any:
    """The caller's own manuscript, if it is editable: a draft, or (allow_revision) a manuscript awaiting its revision."""
    row, view = _load(conn, ctx, policy, ms_id, lock=lock)
    if view != "owner":
        raise Problem(404, "not_found", "Manuscript not found.")
    if row.state_s != "DRAFT" and not (allow_revision and row.state_s in REVISION_STATES):
        raise Problem(409, "not_a_draft", "Only a draft can be changed. A submitted manuscript is locked.")
    return row


def upload_round(row: Any) -> int:
    """Files uploaded while a revision is awaited belong to the NEXT round; everything else to the current one."""
    return int(row.round) + 1 if row.state_s in REVISION_STATES else int(row.round)


def _bump(conn: Connection, ms_id: uuid.UUID) -> int:
    return int(
        conn.execute(
            text(
                "UPDATE manuscripts SET draft_version = draft_version + 1, updated_at = now() WHERE id = :m RETURNING draft_version"
            ),
            {"m": ms_id},
        ).scalar_one()
    )


# ------------------------------------------------------------------ models
class DraftPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(None, max_length=300)
    abstract: str | None = Field(None, max_length=5000)
    keywords: list[Annotated[str, Field(min_length=1, max_length=60)]] | None = Field(None, max_length=15)
    subject: str | None = Field(None, max_length=120)
    article_type: str | None = Field(None, max_length=40)
    jel: list[Annotated[str, Field(min_length=1, max_length=10)]] | None = Field(None, max_length=10)
    funding: str | None = Field(None, max_length=1000)
    suggested_reviewers: str | None = Field(None, max_length=2000)
    excluded_reviewers: str | None = Field(None, max_length=2000)
    if_version: int | None = Field(None, ge=1)


def _check_article_type(value: str | None) -> None:
    if value and value not in get_policy().article_types:
        raise Problem(422, "unknown_article_type", f"'{value}' is not one of this journal's article types.")


class AuthorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    affiliation: str = Field("", max_length=300)
    email: EmailStr | None = None
    orcid: str | None = None
    country: str | None = None
    ror_id: str | None = None
    corresponding: bool = False
    credit_roles: list[str] = Field(default_factory=list, max_length=14)

    @field_validator("country")
    @classmethod
    def _country(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        code = v.strip().upper()
        if code not in get_policy().countries:
            raise ValueError("not a recognised country code (use the two-letter ISO 3166-1 code)")
        return code

    @field_validator("ror_id")
    @classmethod
    def _ror(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        found = ror_normalise(v)
        if found is None:
            raise ValueError("not a valid ROR id (nine characters, for example 03vek6s52, or its ror.org address)")
        return found

    @field_validator("orcid")
    @classmethod
    def _orcid(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not orcid_valid(v):
            raise ValueError("not a valid ORCID iD")
        return v

    @field_validator("credit_roles")
    @classmethod
    def _credit(cls, v: list[str]) -> list[str]:
        bad = [x for x in v if x not in CREDIT_ROLES]
        if bad:
            raise ValueError("unknown CRediT role")
        return sorted(set(v))


class AuthorsPut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authors: list[AuthorIn] = Field(max_length=50)

    @field_validator("authors")
    @classmethod
    def _one_corresponding(cls, v: list[AuthorIn]) -> list[AuthorIn]:
        if sum(a.corresponding for a in v) > 1:
            raise ValueError("only one corresponding author")
        return v


class DeclarationsPut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: dict[str, bool]


# ------------------------------------------------------------------ create / list / read / autosave
@router.post("/manuscripts", status_code=201)
def create_draft(
    request: Request, conn: Conn, ctx: Ctx = Depends(require("ms.create")), policy: Policy = Depends(get_policy_dep)
) -> dict[str, Any]:
    ms_id = conn.execute(
        text("INSERT INTO manuscripts (journal_id, submitter_id) VALUES (:j, :u) RETURNING id"),
        {"j": ctx.journal.id, "u": ctx.user_id},
    ).scalar_one()
    audit.record(
        conn,
        action="ms.draft.create",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="author",
        journal_id=ctx.journal.id,
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(ms_id), "state": "DRAFT", "draft_version": 1}


@router.get("/manuscripts")
def list_manuscripts(
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "queue.view", "ms.metadata")),
    policy: Policy = Depends(get_policy_dep),
    state: str | None = Query(None, max_length=40),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100_000),
) -> dict[str, Any]:
    conds = ["m.submitter_id = :u"] if _can(ctx, policy, "ms.track.own") else []
    if _can(ctx, policy, "queue.view.all") or _can(ctx, policy, "ms.metadata"):
        conds.append("m.state <> 'DRAFT'")
    elif _can(ctx, policy, "queue.view"):
        conds.append("(m.state <> 'DRAFT' AND m.handling_editor_id = :u)")
    if not conds:
        return {"items": [], "limit": limit, "offset": offset}
    if state is not None and state not in policy.states:
        raise Problem(422, "bad_state", "Unknown state filter.")
    rows = conn.execute(
        text(
            "SELECT m.id, m.tracking_no, m.title, m.state::text AS state, m.round, m.submitter_id, m.handling_editor_id, m.received_at, m.updated_at "
            f"FROM manuscripts m WHERE m.journal_id = :j AND ({' OR '.join(conds)}) "
            "AND (CAST(:s AS text) IS NULL OR m.state::text = :s) ORDER BY m.updated_at DESC, m.id LIMIT :l OFFSET :o"
        ),
        {"j": ctx.journal.id, "u": ctx.user_id, "s": state, "l": limit, "o": offset},
    ).all()
    items = []
    for r in rows:
        view = _visibility(
            ctx,
            policy,
            type(
                "R", (), {"submitter_id": r.submitter_id, "state": r.state, "handling_editor_id": r.handling_editor_id}
            ),
        )
        item: dict[str, Any] = {
            "id": str(r.id),
            "tracking_no": r.tracking_no,
            "state": r.state,
            "round": r.round,
            "received_at": r.received_at,
            "updated_at": r.updated_at,
            "view": view,
        }
        if view != "admin":  # the platform administrator sees process metadata, never manuscript content
            item["title"] = r.title
        items.append(item)
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/manuscripts/{id}")
def get_manuscript(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "queue.view", "ms.metadata")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, view = _load(conn, ctx, policy, ms_id)
    base: dict[str, Any] = {
        "id": str(row.id),
        "tracking_no": row.tracking_no,
        "state": row.state_s,
        "round": row.round,
        "received_at": row.received_at,
        "updated_at": row.updated_at,
        "view": view,
    }
    if view == "admin":
        return {**base, "subject": row.subject, "article_type": row.article_type}
    if view == "owner" and not any(policy.can(r, "ms.track.own") for r in ctx.roles):
        raise Problem(403, "forbidden", "You do not have permission for this action.")
    show_authors = view == "owner" or any(policy.can(r, "identity.author") for r in ctx.roles)
    base.update(
        title=row.title,
        abstract=row.abstract,
        keywords=row.keywords,
        subject=row.subject,
        article_type=row.article_type,
        jel=row.jel,
        draft_version=row.draft_version,
    )
    if show_authors:  # a funding statement can name the authors, so it follows the same rule as the author list
        base["funding"] = row.funding
    if show_authors:
        base["authors"] = [
            dict(a)
            for a in conn.execute(
                text(
                    "SELECT name, affiliation, email::text AS email, orcid, country, ror_id, corresponding, credit_roles FROM manuscript_authors WHERE manuscript_id = :m ORDER BY position"
                ),
                {"m": ms_id},
            ).mappings()
        ]
    base["declarations"] = techcheck.latest_declarations(conn, ms_id)
    base["files"] = [
        {
            "id": str(f.id),
            "kind": f.kind,
            "version": f.version,
            "name": f.original_name,
            "size_bytes": f.size_bytes,
            "scan": f.scan,
            "uploaded_at": f.uploaded_at,
            **({"reviewer_visible": f.reviewer_visible} if view == "staff" else {}),
        }
        for f in conn.execute(
            text(
                "SELECT id, kind::text AS kind, version, original_name, size_bytes, scan::text AS scan, uploaded_at, reviewer_visible FROM manuscript_files WHERE manuscript_id = :m ORDER BY kind, version"
            ),
            {"m": ms_id},
        )
    ]
    note = ", note" if view == "staff" else ""
    base["timeline"] = [
        dict(t)
        for t in conn.execute(
            text(
                f"SELECT from_state::text AS from_state, to_state::text AS to_state, at, actor_role{note} FROM timeline_events WHERE manuscript_id = :m ORDER BY id"
            ),
            {"m": ms_id},
        ).mappings()
    ]
    base["decisions"] = [
        {"round": d.round, "type": d.type, "letter": d.letter, "decided_at": d.decided_at, "automatic": d.automatic}
        for d in conn.execute(
            text(
                "SELECT round, type::text AS type, letter, decided_at, automatic FROM editorial_decisions WHERE manuscript_id = :m ORDER BY decided_at, id"
            ),
            {"m": ms_id},
        )
    ]
    base["revision_responses"] = [
        {"round": r.round, "body": r.body, "submitted_at": r.submitted_at}
        for r in conn.execute(
            text("SELECT round, body, submitted_at FROM revision_responses WHERE manuscript_id = :m ORDER BY round"),
            {"m": ms_id},
        )
    ]
    if view == "owner":
        # Anonymised reviewer comments, and ONLY for a round that has an editorial decision (the editor, not the reviewer,
        # speaks to the author first). Neither identity, nor scores, nor recommendation, nor the note to the editor.
        feedback = conn.execute(
            text(
                "SELECT ra.round, rr.comments_to_author FROM review_reports rr JOIN review_assignments ra ON ra.id = rr.assignment_id "
                "WHERE ra.manuscript_id = :m AND EXISTS (SELECT 1 FROM editorial_decisions d WHERE d.manuscript_id = ra.manuscript_id AND d.round = ra.round) "
                "ORDER BY ra.round, md5(ra.id::text)"
            ),
            {"m": ms_id},
        ).all()
        seen: dict[int, int] = {}
        reviews_out = []
        for fb in feedback:
            seen[fb.round] = seen.get(fb.round, 0) + 1
            reviews_out.append(
                {"round": fb.round, "label": f"Reviewer {seen[fb.round]}", "comments": fb.comments_to_author}
            )
        base["reviewer_comments"] = reviews_out
        # Counts only (identity firewall): the author never learns who the reviewers are.
        prog = (
            conn.execute(
                text(
                    "SELECT reviewers_confirmed, invitations_pending, reports_received FROM v_author_review_progress WHERE manuscript_id = :m"
                ),
                {"m": ms_id},
            )
            .mappings()
            .first()
        )
        base["review_progress"] = dict(prog) if prog else None
    else:
        base.update(
            tech_check=row.tech_check,
            screening=row.screening,
            handling_editor_id=str(row.handling_editor_id) if row.handling_editor_id else None,
        )
    return base


@router.patch("/manuscripts/{id}")
def autosave(
    request: Request,
    ms_id: MsId,
    body: DraftPatch,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.create")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row = _owned_draft(conn, ctx, policy, ms_id, allow_revision=True)
    if body.if_version is not None and body.if_version != row.draft_version:
        raise Problem(
            409,
            "version_conflict",
            "This draft was changed elsewhere. Reload it before saving.",
            current_version=row.draft_version,
        )
    fields = body.model_dump(exclude_unset=True, exclude={"if_version"})
    _check_article_type(fields.get("article_type"))
    if fields.get("article_type") == "":
        fields["article_type"] = None
    sets, params = [], {"m": ms_id}
    for k, v in fields.items():
        sets.append(f"{k} = :{k}")
        params[k] = v
    if sets:
        conn.execute(
            text(f"UPDATE manuscripts SET {', '.join(sets)} WHERE id = :m"), params
        )  # column names come from the model, never from the client
    version = _bump(conn, ms_id)
    audit.record(
        conn,
        action="ms.draft.update",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="author",
        journal_id=ctx.journal.id,
        detail={"fields": sorted(fields)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(ms_id), "draft_version": version}


@router.put("/manuscripts/{id}/authors")
def put_authors(
    request: Request,
    ms_id: MsId,
    body: AuthorsPut,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.create")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    _owned_draft(conn, ctx, policy, ms_id)
    conn.execute(text("DELETE FROM manuscript_authors WHERE manuscript_id = :m"), {"m": ms_id})
    for pos, a in enumerate(body.authors, start=1):
        conn.execute(
            text(
                "INSERT INTO manuscript_authors (manuscript_id, position, name, affiliation, email, orcid, country, ror_id, corresponding, credit_roles) VALUES (:m, :p, :n, :a, :e, :o, :y, :i, :c, :r)"
            ),
            {
                "m": ms_id,
                "p": pos,
                "n": a.name.strip(),
                "a": a.affiliation.strip(),
                "e": a.email,
                "o": a.orcid,
                "y": a.country,
                "i": a.ror_id,
                "c": a.corresponding,
                "r": a.credit_roles,
            },
        )
    version = _bump(conn, ms_id)
    audit.record(
        conn,
        action="ms.draft.authors",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="author",
        journal_id=ctx.journal.id,
        detail={"count": len(body.authors)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(ms_id), "draft_version": version, "authors": len(body.authors)}


@router.put("/manuscripts/{id}/declarations")
def put_declarations(
    request: Request,
    ms_id: MsId,
    body: DeclarationsPut,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.create")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    unknown = sorted(set(body.accepted) - set(policy.declarations))
    if unknown:
        raise Problem(422, "unknown_declaration", "Unknown declaration key.", keys=unknown)
    _owned_draft(conn, ctx, policy, ms_id, allow_revision=True)
    current = techcheck.latest_declarations(conn, ms_id)
    changed = {k: v for k, v in body.accepted.items() if current.get(k) != v}
    for k, v in changed.items():  # versioned: each change is a new row, history is kept
        conn.execute(
            text("INSERT INTO declarations (manuscript_id, key, accepted) VALUES (:m, :k, :a)"),
            {"m": ms_id, "k": k, "a": v},
        )
    version = _bump(conn, ms_id)
    audit.record(
        conn,
        action="ms.draft.declarations",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="author",
        journal_id=ctx.journal.id,
        detail={"changed": sorted(changed)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(ms_id), "draft_version": version, "declarations": techcheck.latest_declarations(conn, ms_id)}


# ------------------------------------------------------------------ files
def _prepare_upload(conn: Connection, ctx: Ctx, policy: Policy, ms_id: uuid.UUID) -> None:
    _owned_draft(conn, ctx, policy, ms_id, lock=False, allow_revision=True)
    conn.commit()  # end the read transaction (the body may take minutes to arrive); commit, not rollback: a rollback would also undo the session-level journal scope


def _quarantine_response(file_id: uuid.UUID) -> Problem:
    return Problem(
        422,
        "file_infected",
        "The virus scanner rejected this file; it was deleted. Check your computer and upload a clean copy.",
        file_id=str(file_id),
    )


@router.post("/manuscripts/{id}/files", status_code=201)
async def upload_file(
    request: Request,
    ms_id: MsId,
    kind: UploadKind,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    conn: Conn,
    ctx: Ctx = Depends(require("file.upload.own")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Raw-body upload (`Content-Type: application/octet-stream`). Authorisation and ownership are checked BEFORE a byte is read."""
    await run_in_threadpool(_prepare_upload, conn, ctx, policy, ms_id)
    limit = policy.max_file_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise Problem(413, "too_large", f"Files may be at most {policy.max_file_mb} MB.")
    display = safe_display_name(filename)
    storage, scanner = request.app.state.storage, request.app.state.scanner
    settings = get_settings_dep(request)
    with tempfile.TemporaryDirectory(prefix="jeted-up-") as d:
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
            locked = _owned_draft(
                conn, ctx, policy, ms_id, allow_revision=True
            )  # re-check under the row lock: it may have been submitted meanwhile
            res = register_upload(
                conn,
                storage,
                manuscript_id=ms_id,
                round_=upload_round(locked),
                journal_id=ctx.journal.id,
                user_id=ctx.user_id,
                kind=kind,
                display_name=display,
                tmp_path=tmp,
                sha256=h.hexdigest(),
                size=size,
                info=info,
                ip=client_ip(request),
            )
            _bump(conn, ms_id)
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
            log.exception("scan/finalise failed for file %s", res["id"])
            return "pending"

    status = await run_in_threadpool(phase2)
    if status == "infected":
        raise _quarantine_response(res["id"])
    return {
        "id": str(res["id"]),
        "kind": kind,
        "version": res["version"],
        "scan": status,
        "size_bytes": size,
        "sha256": h.hexdigest(),
    }


def _content_disposition(name: str) -> str:
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "download"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


@router.get("/manuscripts/{id}/files/{file_id}/download")
def download_file(
    request: Request,
    ms_id: MsId,
    file_id: uuid.UUID,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "queue.view")),
    policy: Policy = Depends(get_policy_dep),
) -> StreamingResponse:
    _, view = _load(conn, ctx, policy, ms_id)
    f = conn.execute(
        text(
            "SELECT id, kind::text AS kind, original_name, storage_key, scan::text AS scan, size_bytes FROM manuscript_files WHERE id = :f AND manuscript_id = :m"
        ),
        {"f": file_id, "m": ms_id},
    ).first()
    if f is None or f.scan != "clean":  # fail closed: pending / infected files are never served
        raise Problem(404, "not_found", "File not found.")
    sees_all = view == "owner" or (view == "staff" and any(policy.can(r, "identity.author") for r in ctx.roles))
    if not sees_all and f.kind != "reviewer_copy":
        raise Problem(404, "not_found", "File not found.")
    if view == "admin":
        raise Problem(404, "not_found", "File not found.")
    audit.record(
        conn,
        action="file.download",
        entity=f"file:{file_id}",
        actor_id=ctx.user_id,
        actor_role="author" if view == "owner" else min(ctx.roles, default="unknown"),
        journal_id=ctx.journal.id,
        detail={"manuscript": str(ms_id), "kind": f.kind},
        ip=client_ip(request),
    )
    conn.commit()  # audited BEFORE the first byte leaves
    stream = request.app.state.storage.open(f.storage_key)

    def body() -> Iterator[bytes]:
        try:
            while chunk := stream.read(1 << 16):
                yield chunk
        finally:
            stream.close()

    return StreamingResponse(
        body(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": _content_disposition(f.original_name), "Content-Length": str(f.size_bytes)},
    )


# ------------------------------------------------------------------ submit
def _submission_problems(conn: Connection, policy: Policy, row: Any) -> list[dict[str, str]]:
    probs: list[dict[str, str]] = []

    def p(field: str, msg: str) -> None:
        probs.append({"field": field, "message": msg})

    if not row.title.strip():
        p("title", "A title is required.")
    if len(row.abstract.strip()) < policy.abstract_min_chars:
        p("abstract", f"The abstract needs at least {policy.abstract_min_chars} characters.")
    if len([k for k in row.keywords if k.strip()]) < policy.keywords_min:
        p("keywords", f"At least {policy.keywords_min} keywords are required.")
    if not (row.subject or "").strip():
        p("subject", "Choose a subject area.")
    if not (row.article_type or "").strip():
        p("article_type", "Choose the article type.")
    authors = conn.execute(
        text(
            "SELECT name, affiliation, country, corresponding, email::text AS email FROM manuscript_authors WHERE manuscript_id = :m"
        ),
        {"m": row.id},
    ).all()
    if not authors:
        p("authors", "Add at least one author.")
    for i, a in enumerate(authors, start=1):
        if not a.name.strip() or not a.affiliation.strip():
            p(f"authors.{i}", "Every author needs a name and an affiliation.")
        elif not a.country:
            p(f"authors.{i}", "Every author needs a country (the country of the institution named).")
    if authors and not any(a.corresponding for a in authors):
        p("authors", "Mark one author as the corresponding author.")
    if authors and any(a.corresponding and not a.email for a in authors):
        p("authors", "The corresponding author needs an email address.")
    if (
        conn.execute(
            text(
                "SELECT 1 FROM manuscript_files WHERE manuscript_id = :m AND kind = 'manuscript' AND scan = 'clean' LIMIT 1"
            ),
            {"m": row.id},
        ).first()
        is None
    ):
        p("files", "Upload the manuscript file.")
    decl = techcheck.latest_declarations(conn, row.id)
    missing = [k for k in policy.declarations if not decl.get(k)]
    if missing:
        p("declarations", "All declarations must be accepted: " + ", ".join(missing))
    return probs


@router.post("/manuscripts/{id}/submit")
def submit(
    request: Request,
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.create")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    ip = client_ip(request)
    row = _owned_draft(conn, ctx, policy, ms_id)
    if conn.execute(
        text("SELECT 1 FROM manuscript_files WHERE manuscript_id = :m AND scan = 'pending' LIMIT 1"), {"m": ms_id}
    ).first():
        raise Problem(409, "scan_pending", "A file is still being virus-scanned. Try again in a moment.")
    problems = _submission_problems(conn, policy, row)
    if problems:
        raise Problem(422, "incomplete_submission", "The submission is incomplete.", problems=problems)
    # Transaction A (short, serialised only on the sequence row): number, lock the draft, record the submission.
    resubmission = (
        row.tracking_no is not None
    )  # returned to the author by the editorial office: the number never changes
    if resubmission:
        tracking = row.tracking_no
    else:
        year = datetime.now(UTC).year
        tracking = conn.execute(text("SELECT next_tracking_no(:j, :y)"), {"j": ctx.journal.id, "y": year}).scalar_one()
        conn.execute(
            text("UPDATE manuscripts SET tracking_no = :t, received_at = now() WHERE id = :m"),
            {"t": tracking, "m": ms_id},
        )
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="SUBMITTED",
        actor_role="author",
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note="Resubmitted by the author" if resubmission else "Submitted by the author",
        ip=ip,
    )
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="TECHNICAL_CHECK",
        actor_role="system",
        actor_id=None,
        journal_id=ctx.journal.id,
        note="Automated technical check started",
    )
    queue_email(
        conn,
        to_address=ctx.email,
        to_user_id=ctx.user_id,
        template="submission_received",
        subject=f"{'Resubmission' if resubmission else 'Submission'} received — {tracking}",
        body=f"Thank you. Your manuscript has been received and numbered {tracking}. You can follow its progress in the author portal.",
    )
    conn.commit()
    result: dict[str, Any] = {"id": str(ms_id), "tracking_no": tracking, "state": "TECHNICAL_CHECK"}
    # Transaction B: the technical check can be slow (reads files) and may fail; the submission itself is already safe.
    try:
        result.update(run_technical_check(conn, request.app.state.storage, policy, ctx.journal.id, ms_id))
    except Exception:
        conn.rollback()
        log.exception("technical check failed for %s", ms_id)
        result["technical_check"] = "pending"
    return result


def run_technical_check(
    conn: Connection, storage: Any, policy: Policy, journal_id: uuid.UUID, ms_id: MsId
) -> dict[str, Any]:
    """Run the automated checks, then (if the journal has automation on and nothing is held) move to editorial screening."""
    conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(journal_id)})
    result = techcheck.run(conn, policy, storage, ms_id)
    s = conn.execute(text("SELECT settings FROM journals WHERE id = :j"), {"j": journal_id}).scalar_one() or {}
    auto = {**policy.automation_defaults, **{k: bool(v) for k, v in (s.get("automation") or {}).items()}}
    out: dict[str, Any] = {"technical_check": "held" if result["hold"] else "passed", "hold": result["hold"]}
    if auto.get("autoScreen") and not result["hold"]:
        transition(
            conn,
            policy,
            manuscript_id=ms_id,
            to_state="EDITORIAL_SCREENING",
            actor_role="system",
            actor_id=None,
            journal_id=journal_id,
            note="Technical check passed",
        )
        out["state"] = "EDITORIAL_SCREENING"
    else:
        reason = "; ".join(result["hold"]) or "automatic screening is switched off"
        notify_role(conn, journal_id, "eic", f"A submission needs attention at the technical check: {reason}")
        out["state"] = "TECHNICAL_CHECK"
    audit.record(
        conn,
        action="ms.techcheck",
        entity=f"manuscript:{ms_id}",
        actor_id=None,
        actor_role="system",
        journal_id=journal_id,
        detail={"hold": result["hold"]},
    )
    conn.commit()
    return out
