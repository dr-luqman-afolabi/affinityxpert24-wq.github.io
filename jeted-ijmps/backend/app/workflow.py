"""The ONE place a manuscript changes state. Every transition is validated against policy.json, serialised by a row lock,
and writes the timeline event and the audit event in the same transaction as the state change."""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

from app import audit
from app.errors import Problem
from app.policy import Policy


def transition(
    conn: Connection,
    policy: Policy,
    *,
    manuscript_id: uuid.UUID,
    to_state: str,
    actor_role: str,
    actor_id: uuid.UUID | None,
    journal_id: uuid.UUID,
    note: str = "",
    ip: str | None = None,
) -> str:
    row = conn.execute(
        text("SELECT state::text AS state FROM manuscripts WHERE id = :m FOR UPDATE"), {"m": manuscript_id}
    ).first()
    if row is None:
        raise Problem(404, "not_found", "Manuscript not found.")
    from_state = row.state
    if to_state not in policy.transitions.get(from_state, {}):
        raise Problem(409, "illegal_transition", f"A manuscript cannot move from {from_state} to {to_state}.")
    if not policy.can_transition(actor_role, from_state, to_state):
        raise Problem(403, "forbidden", "You may not make this change.")
    conn.execute(
        text(
            "UPDATE manuscripts SET state = CAST(:t AS ms_state), state_entered_at = now(), updated_at = now() WHERE id = :m"
        ),
        {"t": to_state, "m": manuscript_id},
    )
    conn.execute(
        text(
            "INSERT INTO timeline_events (manuscript_id, from_state, to_state, actor_id, actor_role, note) "
            "VALUES (:m, CAST(:f AS ms_state), CAST(:t AS ms_state), :a, :r, :n)"
        ),
        {"m": manuscript_id, "f": from_state, "t": to_state, "a": actor_id, "r": actor_role, "n": note},
    )
    audit.record(
        conn,
        action="state.transition",
        entity=f"manuscript:{manuscript_id}",
        actor_id=actor_id,
        actor_role=actor_role,
        journal_id=journal_id,
        detail={"from": from_state, "to": to_state, "note": note},
        ip=ip,
    )
    if to_state == "DECISION_PENDING" or to_state in policy.terminal_states:
        _close_open_reviews(conn, manuscript_id, journal_id)
    return str(from_state)


def _close_open_reviews(conn: Connection, manuscript_id: uuid.UUID, journal_id: uuid.UUID) -> None:
    """A manuscript that reaches the decision stage, or is withdrawn/rejected, has no open review requests left:
    the reviewers lose access at once (invitation links die, files stop downloading) and are told."""
    closed = conn.execute(
        text(
            "UPDATE review_assignments SET status = 'cancelled', cancelled_at = now(), "
            "cancel_reason = 'Review closed: the manuscript moved on' "
            "WHERE manuscript_id = :m AND status IN ('invited', 'accepted') RETURNING id, reviewer_id"
        ),
        {"m": manuscript_id},
    ).all()
    if not closed:
        return
    conn.execute(
        text("UPDATE email_tokens SET used_at = now() WHERE assignment_id = ANY(:i) AND used_at IS NULL"),
        {"i": [c.id for c in closed]},
    )
    for c in closed:
        audit.record(
            conn,
            action="review.cancel",
            entity=f"review:{c.id}",
            actor_id=None,
            actor_role="system",
            journal_id=journal_id,
            detail={"manuscript": str(manuscript_id), "why": "manuscript moved on"},
        )
        notify_user(conn, c.reviewer_id, "A review request was closed because the editor has moved on.")


def notify_role(conn: Connection, journal_id: uuid.UUID, role: str, message: str, link: str | None = None) -> None:
    conn.execute(
        text(
            "INSERT INTO notifications (user_id, text, link) SELECT user_id, :t, :l FROM journal_roles WHERE journal_id = :j AND role = CAST(:r AS journal_role)"
        ),
        {"t": message, "l": link, "j": journal_id, "r": role},
    )


def notify_user(conn: Connection, user_id: uuid.UUID, message: str, link: str | None = None) -> None:
    conn.execute(
        text("INSERT INTO notifications (user_id, text, link) VALUES (:u, :t, :l)"),
        {"u": user_id, "t": message, "l": link},
    )
