"""Audit service: every state-changing action writes one audit_events row in the SAME transaction as the change.

The hash chain is computed by a database trigger (schema.sql), so the application cannot forge or reorder it.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import Connection, text

_SENSITIVE = ("password", "token", "secret", "code", "authorization", "cookie")


def redact(detail: dict[str, Any]) -> dict[str, Any]:
    """Never let credentials into the audit trail (it is append-only: a leak could not be removed)."""
    out: dict[str, Any] = {}
    for k, v in detail.items():
        if any(s in k.lower() for s in _SENSITIVE):
            out[k] = "[redacted]"
        elif isinstance(v, dict):
            out[k] = redact(v)
        else:
            out[k] = v
    return out


def record(
    conn: Connection,
    *,
    action: str,
    entity: str,
    actor_id: uuid.UUID | None,
    actor_role: str,
    journal_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    conn.execute(
        text(
            "INSERT INTO audit_events (journal_id, actor_id, actor_role, action, entity, detail, ip, user_agent) "
            "VALUES (:j, :a, :r, :action, :entity, CAST(:d AS jsonb), CAST(:ip AS inet), :ua)"
        ),
        {
            "j": journal_id,
            "a": actor_id,
            "r": actor_role,
            "action": action,
            "entity": entity,
            "d": json.dumps(redact(detail or {}), default=str),
            "ip": ip,
            "ua": (user_agent or "")[:300] or None,
        },
    )
