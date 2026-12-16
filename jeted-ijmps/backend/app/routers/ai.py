"""B7a: advisory AI helpers for editors — a scope hint and a reference/DOI check — plus the journal's AI switches and the log.

Nothing here changes a manuscript, a state or a decision. Every call is logged in `ai_invocations` and audited (`ai.invoke`);
the editor then records whether the hint was used (`ai.decide`). The only external call is the DOI-registry lookup: DOI strings
only, off by default, needs the deployment switch AND the journal switch (see app/ai.py).
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from app import ai, audit
from app.anonymise import body_text
from app.config import Settings
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, get_settings_dep, require
from app.errors import Problem
from app.policy import Policy
from app.routers.editorial import _staff_manuscript
from app.routers.manuscripts import MsId

router = APIRouter(tags=["ai"])
Conn = Annotated[Connection, Depends(get_conn)]
HISTORY_LIMIT = 50
MAX_TEXT_BYTES = 40 * 1024 * 1024


def _journal_ai(conn: Connection, ctx: Ctx) -> dict[str, Any]:
    row = conn.execute(text("SELECT settings FROM journals WHERE id = :j"), {"j": ctx.journal.id}).one()
    return ai.ai_settings(row.settings)


def _audit(
    request: Request, conn: Connection, ctx: Ctx, ms_id: Any, detail: dict[str, Any], action: str = "ai.invoke"
) -> None:
    audit.record(
        conn,
        action=action,
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail=detail,
        ip=client_ip(request),
    )


@router.post("/manuscripts/{id}/ai/scope-hint")
def scope_hint(
    request: Request,
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Which journal scope terms the title, abstract, keywords and subject mention. A local rule; the editor judges scope."""
    row = _staff_manuscript(conn, ctx, policy, ms_id, lock=False)
    cfg = _journal_ai(conn, ctx)
    result = ai.scope_hint(row.title or "", row.abstract or "", row.keywords or [], row.subject, cfg["scopeTerms"])
    inv = ai.log_invocation(
        conn,
        purpose="scope_hint",
        model="scope-terms-v1",
        external=False,
        data_class="derived",
        journal_id=ctx.journal.id,
        manuscript_id=ms_id,
        actor_id=ctx.user_id,
        result={"hits": result["hits"], "flag": result["flag"]},
    )
    _audit(
        request,
        conn,
        ctx,
        ms_id,
        {"purpose": "scope_hint", "model": "scope-terms-v1", "external": False, "invocation": inv},
    )
    conn.commit()
    return {"invocation_id": inv, "model": "scope-terms-v1", "advisory": True, **result}


class ReferenceCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lookup: bool = Field(False, description="Ask the public DOI registry whether each DOI exists (needs both switches)")


def _manuscript_body(conn: Connection, request: Request, ms_id: Any) -> str:
    f = conn.execute(
        text(
            "SELECT storage_key, original_name, size_bytes FROM manuscript_files "
            "WHERE manuscript_id = :m AND kind = 'manuscript' AND scan = 'clean' ORDER BY version DESC LIMIT 1"
        ),
        {"m": ms_id},
    ).first()
    if f is None:
        raise Problem(409, "no_clean_file", "There is no scanned manuscript file to read yet.")
    if f.size_bytes > MAX_TEXT_BYTES:
        raise Problem(413, "file_too_large", "The manuscript file is too large to read for this check.")
    ext = f.original_name.rsplit(".", 1)[-1].lower()
    if ext not in ("docx", "pdf"):
        raise Problem(422, "unsupported_file", "Only DOCX and PDF manuscripts can be read for this check.")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / f"m.{ext}"
        with request.app.state.storage.open(f.storage_key) as src, p.open("wb") as dst:
            while chunk := src.read(65536):
                dst.write(chunk)
        try:
            return body_text(p, ext)
        except Exception as exc:
            raise Problem(422, "unreadable_file", "The manuscript's text could not be read.") from exc


@router.post("/manuscripts/{id}/ai/reference-check")
def reference_check(
    request: Request,
    ms_id: MsId,
    body: ReferenceCheckIn,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Find the DOIs in the manuscript and check them: always for syntax and repeats; with `lookup`, against the public registry.

    Only DOI strings ever leave the system, and only when the deployment and the journal have both switched lookups on."""
    _staff_manuscript(conn, ctx, policy, ms_id, lock=False)
    cfg = _journal_ai(conn, ctx)
    if body.lookup and not (settings.ai_external_allowed and cfg["referenceLookup"]):
        raise Problem(
            409,
            "external_lookup_off",
            "DOI-registry lookups are switched off for this journal or this deployment.",
            deployment_allows=settings.ai_external_allowed,
            journal_allows=cfg["referenceLookup"],
        )
    text_body = _manuscript_body(conn, request, ms_id)
    conn.commit()  # reading the file can be slow; do not hold the transaction open across the registry calls
    client = request.app.state.crossref if body.lookup else None
    result = ai.check_references(text_body, client)
    model = "doi-syntax-v1+crossref-public-api" if body.lookup else "doi-syntax-v1"
    inv = ai.log_invocation(
        conn,
        purpose="reference_check",
        model=model,
        external=body.lookup,
        data_class="identifiers_only" if body.lookup else "derived",
        journal_id=ctx.journal.id,
        manuscript_id=ms_id,
        actor_id=ctx.user_id,
        result=result,
    )
    _audit(
        request,
        conn,
        ctx,
        ms_id,
        {
            "purpose": "reference_check",
            "model": model,
            "external": body.lookup,
            "invocation": inv,
            "dois": result["dois_found"],
        },
    )
    conn.commit()
    return {"invocation_id": inv, "model": model, "advisory": True, "external": body.lookup, **result}


@router.get("/manuscripts/{id}/ai/history")
def history(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    _staff_manuscript(conn, ctx, policy, ms_id, lock=False)
    rows = conn.execute(
        text(
            "SELECT id, at, purpose, model, external, data_class, accepted_by_human, decided_at, result "
            "FROM ai_invocations WHERE manuscript_id = :m AND journal_id = :j ORDER BY id DESC LIMIT :n"
        ),
        {"m": ms_id, "j": ctx.journal.id, "n": HISTORY_LIMIT},
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "at": r.at.isoformat(),
                "purpose": r.purpose,
                "model": r.model,
                "external": r.external,
                "data_class": r.data_class,
                "accepted_by_human": r.accepted_by_human,
                "decided_at": r.decided_at.isoformat() if r.decided_at else None,
                "result": r.result,
            }
            for r in rows
        ]
    }


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool


@router.post("/ai/invocations/{invocation_id}/decision")
def decide(
    request: Request,
    invocation_id: int,
    body: DecisionIn,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """The human records whether the hint was used. Once; only by the editor or EiC who can act on that manuscript."""
    inv = conn.execute(
        text(
            "SELECT id, manuscript_id, purpose, accepted_by_human FROM ai_invocations WHERE id = :i AND journal_id = :j"
        ),
        {"i": invocation_id, "j": ctx.journal.id},
    ).first()
    if inv is None or inv.manuscript_id is None:
        raise Problem(404, "not_found", "No such AI result.")
    _staff_manuscript(conn, ctx, policy, inv.manuscript_id, lock=False)
    if inv.accepted_by_human is not None:
        raise Problem(409, "already_decided", "A decision on this result was already recorded.")
    conn.execute(
        text(
            "UPDATE ai_invocations SET accepted_by_human = :a, decided_by = :u, decided_at = now() "
            "WHERE id = :i AND accepted_by_human IS NULL"
        ),
        {"a": body.accepted, "u": ctx.user_id, "i": invocation_id},
    )
    _audit(
        request,
        conn,
        ctx,
        inv.manuscript_id,
        {"invocation": invocation_id, "purpose": inv.purpose, "accepted": body.accepted},
        action="ai.decide",
    )
    conn.commit()
    return {"id": invocation_id, "accepted": body.accepted}


class AiSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_lookup: bool = False
    scope_terms: list[Annotated[str, Field(min_length=2, max_length=60)]] | None = Field(None, max_length=100)


def _public_ai_settings(cfg: dict[str, Any], settings: Settings) -> dict[str, Any]:
    return {
        "reference_lookup": cfg["referenceLookup"],
        "scope_terms": cfg["scopeTerms"],
        "deployment_allows_external": settings.ai_external_allowed,
        "external_lookup_effective": cfg["referenceLookup"] and settings.ai_external_allowed,
    }


@router.get("/admin/settings/ai")
def get_ai_settings(
    conn: Conn, ctx: Ctx = Depends(require("settings")), settings: Settings = Depends(get_settings_dep)
) -> dict[str, Any]:
    return _public_ai_settings(_journal_ai(conn, ctx), settings)


@router.put("/admin/settings/ai")
def put_ai_settings(
    request: Request,
    body: AiSettingsIn,
    conn: Conn,
    ctx: Ctx = Depends(require("settings")),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    new: dict[str, Any] = {"referenceLookup": body.reference_lookup}
    if body.scope_terms is not None:
        new["scopeTerms"] = sorted({t.strip().lower() for t in body.scope_terms if t.strip()})
    conn.execute(
        text(
            "UPDATE journals SET settings = jsonb_set(COALESCE(settings, '{}'::jsonb), '{ai}', CAST(:v AS jsonb)) WHERE id = :j"
        ),
        {"v": json.dumps(new), "j": ctx.journal.id},
    )
    audit.record(
        conn,
        action="settings.ai",
        entity=f"journal:{ctx.journal.id}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"reference_lookup": body.reference_lookup, "scope_terms": len(new.get("scopeTerms", []))},
        ip=client_ip(request),
    )
    conn.commit()
    return _public_ai_settings(_journal_ai(conn, ctx), settings)
