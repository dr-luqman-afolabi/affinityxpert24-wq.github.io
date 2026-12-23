"""Administration: role management (users.manage) and the audit log with chain verification (audit.view)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app import audit
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, require
from app.errors import Problem
from app.policy import Policy

router = APIRouter()
GRANTABLE = {"author", "reviewer", "editor", "eic", "office", "production", "admin", "integrity"}


class RolesRequest(BaseModel):
    roles: list[str] = Field(max_length=8)


@router.put("/admin/users/{user_id}/roles")
def set_roles(
    user_id: uuid.UUID,
    body: RolesRequest,
    request: Request,
    ctx: Ctx = Depends(require("users.manage")),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    wanted = set(body.roles)
    if not wanted <= GRANTABLE:
        raise Problem(422, "unknown_role", "Unknown role.")
    if user_id == ctx.user_id:
        raise Problem(403, "self_change", "Administrators cannot change their own roles.")  # separation of duties
    if conn.execute(text("SELECT 1 FROM users WHERE id = :u AND status = 'active'"), {"u": user_id}).first() is None:
        raise Problem(404, "not_found", "User not found.")
    before = {
        r[0]
        for r in conn.execute(
            text("SELECT role::text FROM journal_roles WHERE user_id=:u AND journal_id=:j"),
            {"u": user_id, "j": ctx.journal.id},
        )
    }
    conn.execute(
        text("DELETE FROM journal_roles WHERE user_id=:u AND journal_id=:j AND role::text <> ALL(:keep)"),
        {"u": user_id, "j": ctx.journal.id, "keep": sorted(wanted)},
    )
    for r in wanted - before:
        conn.execute(
            text(
                "INSERT INTO journal_roles (user_id, journal_id, role, granted_by) VALUES (:u,:j,CAST(:r AS journal_role),:g)"
            ),
            {"u": user_id, "j": ctx.journal.id, "r": r, "g": ctx.user_id},
        )
    # Privilege change => every existing session of that user is revoked, so stale authority cannot linger.
    conn.execute(
        text("UPDATE sessions SET revoked_at = now() WHERE user_id = :u AND revoked_at IS NULL"), {"u": user_id}
    )
    audit.record(
        conn,
        action="user.roles",
        entity=f"user:{user_id}",
        actor_id=ctx.user_id,
        actor_role=_acting_role(ctx),
        journal_id=ctx.journal.id,
        detail={"before": sorted(before), "after": sorted(wanted)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"user_id": str(user_id), "roles": sorted(wanted)}


@router.get("/admin/audit")
def audit_log(
    policy: Policy = Depends(get_policy_dep),
    ctx: Ctx = Depends(require("audit.view")),
    conn: Connection = Depends(get_conn),
    limit: int = Query(50, ge=1, le=200),
    before_seq: int | None = Query(None, ge=1),
    verify: bool = True,
) -> dict[str, Any]:
    rows = (
        conn.execute(
            text(
                "SELECT seq, at, actor_id, actor_role, action, entity, detail FROM audit_events "
                "WHERE (CAST(:b AS bigint) IS NULL OR seq < :b) AND (journal_id = :j OR journal_id IS NULL) ORDER BY seq DESC LIMIT :l"
            ),
            {"b": before_seq, "j": ctx.journal.id, "l": limit},
        )
        .mappings()
        .all()
    )
    # Identity firewall: only holders of `identity.reviewer` (editors, EiC) may learn WHO a reviewer's action belongs to.
    # For everyone else (administrator, integrity officer) reviewer actions show the role, not the person.
    sees_reviewers = any(policy.can(role, "identity.reviewer") for role in ctx.roles)

    def entry(r: Any) -> dict[str, Any]:
        e = {**dict(r), "actor_id": str(r["actor_id"]) if r["actor_id"] else None, "at": r["at"].isoformat()}
        if not sees_reviewers and r["actor_role"] == "reviewer":
            e["actor_id"] = None
        return e

    out: dict[str, Any] = {"entries": [entry(r) for r in rows]}
    if verify:  # O(n) over the whole chain; B8 moves this to a scheduled job with a cached result
        bad = conn.execute(text("SELECT verify_audit_chain()")).scalar_one()
        out["chain"] = {"intact": bad is None, "first_bad_seq": bad}
    return out


def _acting_role(ctx: Ctx) -> str:
    return "admin" if "admin" in ctx.roles else min(ctx.roles)
