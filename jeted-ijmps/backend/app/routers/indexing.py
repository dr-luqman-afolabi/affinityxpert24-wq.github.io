"""Indexing readiness dashboard (read for the Editor-in-Chief and admins; the details it depends on are set by those who run the journal).

It computes everything from data this system holds and never contacts an index, Crossref or any other site.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text

from app import audit, indexing, publication
from app.config import Settings
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, get_settings_dep, require
from app.errors import Problem
from app.policy import Policy
from app.routers.production import _actor_label

router = APIRouter(tags=["indexing"])
Conn = Annotated[Connection, Depends(get_conn)]


class BoardMember(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    affiliation: str = Field(min_length=2, max_length=300)
    country: str | None = Field(None, max_length=100)


class TrackerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deadline: date | None = None
    status: str | None = None
    action: str | None = Field(None, max_length=300)
    owner: str | None = Field(None, max_length=100)
    docs: dict[str, bool] = Field(default_factory=dict, max_length=20)


class IndexingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issues_per_year: int | None = Field(None, ge=0, le=12)
    facts: dict[str, bool] | None = None
    board: list[BoardMember] | None = Field(None, max_length=40)
    tracker: dict[str, TrackerIn] | None = None

    @field_validator("facts")
    @classmethod
    def _known_facts(cls, v: dict[str, bool] | None) -> dict[str, bool] | None:
        if v and (bad := set(v) - set(indexing.MANUAL_FACTS)):
            raise ValueError(f"unknown statement(s): {', '.join(sorted(bad))}")
        return v


def _journal(conn: Connection, ctx: Ctx) -> Any:
    return publication.journal_row(conn, ctx.journal.id)


@router.get("/admin/indexing")
def get_readiness(
    conn: Conn,
    ctx: Ctx = Depends(require("analytics")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    return indexing.report(conn, settings, policy, _journal(conn, ctx))


@router.put("/admin/indexing")
def put_details(
    request: Request,
    body: IndexingIn,
    conn: Conn,
    ctx: Ctx = Depends(require("settings")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Record what the system cannot see for itself: the issue plan, the board, confirmations, and the application tracker."""
    j = _journal(conn, ctx)
    cur = dict((j.settings or {}).get("indexing") or {})
    ids = {ix["id"]: len(ix.get("docs") or []) for ix in policy.raw["indexing"]}  # type: ignore[attr-defined]
    if body.issues_per_year is not None:
        cur["issues_per_year"] = body.issues_per_year
    if body.facts is not None:
        cur["facts"] = {**(cur.get("facts") or {}), **body.facts}
    if body.board is not None:
        cur["board"] = [m.model_dump(exclude_none=True) for m in body.board]
    if body.tracker is not None:
        tr = dict(cur.get("tracker") or {})
        for k, t in body.tracker.items():
            if k not in ids:
                raise Problem(422, "unknown_index", f"There is no index called '{k}'.")
            if bad := [d for d in t.docs if not (d.isdigit() and int(d) < ids[k])]:
                raise Problem(422, "unknown_document", f"{k} has no document number {', '.join(bad)}.")
            old = dict(tr.get(k) or {})
            if t.status is not None:
                if t.status not in policy.raw["indexing_status"]:  # type: ignore[operator]
                    raise Problem(422, "unknown_status", f"'{t.status}' is not a status the dashboard uses.")
                old["status"] = t.status
            for field in ("action", "owner"):
                if field in t.model_fields_set:
                    old[field] = (getattr(t, field) or "").strip()
            old["docs"] = {**(old.get("docs") or {}), **t.docs}
            if "deadline" in t.model_fields_set:
                old["deadline"] = t.deadline.isoformat() if t.deadline else ""
            tr[k] = old
        cur["tracker"] = tr
    conn.execute(
        text(
            "UPDATE journals SET settings = jsonb_set(COALESCE(settings, '{}'::jsonb), '{indexing}', CAST(:v AS jsonb)) WHERE id = :j"
        ),
        {"v": json.dumps(cur), "j": ctx.journal.id},
    )
    audit.record(
        conn,
        action="settings.indexing",
        entity=f"journal:{ctx.journal.id}",
        actor_id=ctx.user_id,
        actor_role=_actor_label(ctx),
        journal_id=ctx.journal.id,
        detail={"changed": sorted(body.model_dump(exclude_none=True))},
        ip=client_ip(request),
    )
    conn.commit()
    return indexing.report(conn, settings, policy, _journal(conn, ctx))
