"""B3: screening, editor assignment (+ conflict of interest), decisions, revisions and rounds, correspondence, deadlines.

Every state change goes through `workflow.transition` (policy-checked, row-locked; timeline + audit in the same transaction),
and the database independently refuses an illegal edge or a change without its timeline/audit rows (migration 0005).
Editorial judgement is human except where the reviewers agree: then `autodecide` issues the decision by a fixed rule (switchable per journal).
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from app import audit, techcheck
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, require, require_any
from app.errors import Problem
from app.mailer import queue_email
from app.policy import Policy
from app.routers.manuscripts import REVISION_STATES, MsId, _can, _load
from app.workflow import notify_role, notify_user, transition

log = logging.getLogger("jeted.editorial")
router = APIRouter(tags=["editorial"])
Conn = Annotated[Connection, Depends(get_conn)]

DECISION_TARGET = {"accept": "ACCEPTED", "minor": "MINOR_REVISION", "major": "MAJOR_REVISION", "reject": "REJECTED"}
REASSIGNABLE = ("EDITOR_ASSIGNED", "REVIEWERS_INVITED", "IN_REVIEW", "DECISION_PENDING", "REVISION_SUBMITTED")
MAX_EXTENSION_TOTAL_DAYS = 90
MESSAGES_PER_HOUR = 20


# ------------------------------------------------------------------ shared helpers
def _norm(s: str | None) -> str:
    return (s or "").strip().lower()


def _staff_manuscript(conn: Connection, ctx: Ctx, policy: Policy, ms_id: uuid.UUID, *, lock: bool = True) -> Any:
    """Row-locked manuscript for an editorial action. The submitter and anyone who is a listed author are refused."""
    row, view = _load(conn, ctx, policy, ms_id, lock=lock)
    if view != "staff":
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


def _acting_role(policy: Policy, ctx: Ctx, from_state: str, to_state: str) -> str:
    for role in sorted(ctx.roles):
        if policy.can_transition(role, from_state, to_state):
            return role
    raise Problem(403, "forbidden", "Your role may not make this change.")


def _expect_state(row: Any, *states: str) -> None:
    if row.state_s not in states:
        raise Problem(
            409, "wrong_state", f"This is not possible while the manuscript is {row.state_s}.", state=row.state_s
        )


def _corresponding(conn: Connection, ms_id: uuid.UUID, row: Any) -> tuple[uuid.UUID, str]:
    r = conn.execute(text("SELECT u.id, u.email::text FROM users u WHERE u.id = :s"), {"s": row.submitter_id}).one()
    return r[0], r[1]


def _tell_author(conn: Connection, row: Any, subject: str, body: str, template: str) -> None:
    uid, email = _corresponding(conn, row.id, row)
    notify_user(conn, uid, subject)
    queue_email(conn, to_address=email, to_user_id=uid, template=template, subject=subject, body=body)


def _handler(conn: Connection, row: Any, journal_id: uuid.UUID, message: str) -> None:
    if row.handling_editor_id:
        notify_user(conn, row.handling_editor_id, message)
    else:
        notify_role(conn, journal_id, "eic", message)


def _journal_deadlines(conn: Connection, ctx: Ctx, policy: Policy) -> dict[str, int]:
    s = conn.execute(text("SELECT settings FROM journals WHERE id = :j"), {"j": ctx.journal.id}).scalar_one() or {}
    return {**policy.default_deadlines_days, **{k: int(v) for k, v in (s.get("deadlines") or {}).items()}}


# ------------------------------------------------------------------ screening, return to author, desk rejection
class ScreeningIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: bool
    format: bool
    similarity: float | None = Field(None, ge=0, le=100)  # percent, recorded by the human who ran the check
    notes: str | None = Field(None, max_length=2000)


@router.post("/manuscripts/{id}/screening")
def screening(
    request: Request,
    ms_id: MsId,
    body: ScreeningIn,
    conn: Conn,
    ctx: Ctx = Depends(require("screen")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """A person confirms scope and format (and records the similarity result). Only then can an editor be assigned."""
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "TECHNICAL_CHECK", "EDITORIAL_SCREENING")
    if not (body.scope and body.format):
        raise Problem(
            422, "screening_incomplete", "Confirm that the manuscript is in scope and in the required format."
        )
    if row.state_s == "TECHNICAL_CHECK":  # a held submission released by a person
        role = _acting_role(policy, ctx, "TECHNICAL_CHECK", "EDITORIAL_SCREENING")
        transition(
            conn,
            policy,
            manuscript_id=ms_id,
            to_state="EDITORIAL_SCREENING",
            actor_role=role,
            actor_id=ctx.user_id,
            journal_id=ctx.journal.id,
            note="Technical check reviewed and released by a person",
            ip=client_ip(request),
        )
    record = {
        "scope": body.scope,
        "format": body.format,
        "similarity": body.similarity,
        "notes": body.notes,
        "passed_at": datetime.now(UTC).isoformat(),
        "by": str(ctx.user_id),
    }
    conn.execute(
        text("UPDATE manuscripts SET screening = CAST(:s AS jsonb), updated_at = now() WHERE id = :m"),
        {"s": json.dumps(record), "m": ms_id},
    )
    audit.record(
        conn,
        action="ms.screening",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"scope": body.scope, "format": body.format, "similarity": body.similarity},
        ip=client_ip(request),
    )
    notify_role(conn, ctx.journal.id, "eic", f"{row.tracking_no} passed screening and awaits an editor.")
    conn.commit()
    return {"id": str(ms_id), "state": "EDITORIAL_SCREENING", "screening": record}


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=5000)


class WithdrawIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=5000)


@router.post("/manuscripts/{id}/return-to-author")
def return_to_author(
    request: Request,
    ms_id: MsId,
    body: ReasonIn,
    conn: Conn,
    ctx: Ctx = Depends(require("decide")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """A held submission goes back to its author to fix (the tracking number is kept). Not a rejection."""
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "TECHNICAL_CHECK")
    role = _acting_role(policy, ctx, "TECHNICAL_CHECK", "DRAFT")
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="DRAFT",
        actor_role=role,
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note="Returned to the author",
        ip=client_ip(request),
    )
    conn.execute(
        text("INSERT INTO messages (manuscript_id, sender_id, body) VALUES (:m, :u, :b)"),
        {"m": ms_id, "u": ctx.user_id, "b": "Returned for correction: " + body.reason.strip()},
    )
    _tell_author(
        conn,
        row,
        f"Action needed on {row.tracking_no}",
        f"Your submission {row.tracking_no} needs a correction before it can proceed:\n\n{body.reason.strip()}\n\n"
        "Please edit it and submit again; the tracking number stays the same.",
        "returned_to_author",
    )
    conn.commit()
    return {"id": str(ms_id), "state": "DRAFT"}


class LetterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    letter: str = Field(min_length=20, max_length=20000)


def _record_decision(conn: Connection, row: Any, ctx: Ctx, kind: str, letter: str) -> None:
    conn.execute(
        text(
            "INSERT INTO editorial_decisions (manuscript_id, round, type, letter, decided_by) "
            "VALUES (:m, :r, CAST(:t AS decision_type), :l, :u)"
        ),
        {"m": row.id, "r": row.round, "t": kind, "l": letter.strip(), "u": ctx.user_id},
    )


@router.post("/manuscripts/{id}/desk-reject")
def desk_reject(
    request: Request,
    ms_id: MsId,
    body: LetterIn,
    conn: Conn,
    ctx: Ctx = Depends(require("decide")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Rejection before peer review. Always a person, always with a reasoned letter to the author."""
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "EDITORIAL_SCREENING", "EDITOR_ASSIGNED")
    role = _acting_role(policy, ctx, row.state_s, "REJECTED")
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="REJECTED",
        actor_role=role,
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note="Desk rejection",
        ip=client_ip(request),
    )
    _record_decision(conn, row, ctx, "desk_reject", body.letter)
    _tell_author(conn, row, f"Decision on {row.tracking_no}", body.letter.strip(), "decision_desk_reject")
    conn.commit()
    return {"id": str(ms_id), "state": "REJECTED"}


# ------------------------------------------------------------------ editor assignment (+ conflict of interest)
class AssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    editor_id: uuid.UUID


def editor_conflicts(conn: Connection, ms_id: uuid.UUID, submitter_id: uuid.UUID, candidate: uuid.UUID) -> list[str]:
    """Reasons a candidate must not handle this manuscript. Empty list = no conflict found (a person still judges)."""
    cand = conn.execute(
        text("SELECT email::text AS email, orcid, affiliation, name FROM users WHERE id = :u"), {"u": candidate}
    ).one()
    reasons: list[str] = []
    if candidate == submitter_id:
        reasons.append("is the submitter")
    authors = conn.execute(
        text("SELECT name, affiliation, email::text AS email, orcid FROM manuscript_authors WHERE manuscript_id = :m"),
        {"m": ms_id},
    ).all()
    for a in authors:
        if (a.email and _norm(a.email) == _norm(cand.email)) or (a.orcid and cand.orcid and a.orcid == cand.orcid):
            reasons.append("is listed as an author")
            break
    if any(_norm(a.name) == _norm(cand.name) for a in authors) and "is listed as an author" not in reasons:
        reasons.append("has the same name as an author")
    if any(_norm(a.affiliation) and _norm(a.affiliation) == _norm(cand.affiliation) for a in authors):
        reasons.append(f"shares an institution with an author ({cand.affiliation})")
    if conn.execute(
        text(
            "SELECT 1 FROM review_assignments WHERE manuscript_id = :m AND reviewer_id = :u "
            "AND status IN ('invited', 'accepted', 'submitted') LIMIT 1"
        ),
        {"m": ms_id, "u": candidate},
    ).first():
        reasons.append("is a reviewer of this manuscript")
    return reasons


@router.post("/manuscripts/{id}/assign-editor")
def assign_editor(
    request: Request,
    ms_id: MsId,
    body: AssignIn,
    conn: Conn,
    ctx: Ctx = Depends(require("assign")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "EDITORIAL_SCREENING", *REASSIGNABLE)
    if row.state_s == "EDITORIAL_SCREENING" and not (row.screening and row.screening.get("passed_at")):
        raise Problem(409, "screening_required", "Complete screening before assigning an editor.")
    holds = conn.execute(
        text(
            "SELECT 1 FROM journal_roles r JOIN users u ON u.id = r.user_id WHERE r.user_id = :u AND r.journal_id = :j "
            "AND r.role IN ('editor', 'eic') AND u.status = 'active' LIMIT 1"
        ),
        {"u": body.editor_id, "j": ctx.journal.id},
    ).first()
    if holds is None:
        raise Problem(422, "not_an_editor", "That person is not an active editor of this journal.")
    reasons = editor_conflicts(conn, ms_id, row.submitter_id, body.editor_id)
    if reasons:
        raise Problem(409, "conflict_of_interest", "Conflict of interest: choose another editor.", reasons=reasons)
    previous = row.handling_editor_id
    if row.state_s == "EDITORIAL_SCREENING":
        transition(
            conn,
            policy,
            manuscript_id=ms_id,
            to_state="EDITOR_ASSIGNED",
            actor_role="eic",
            actor_id=ctx.user_id,
            journal_id=ctx.journal.id,
            note="Handling editor assigned",
            ip=client_ip(request),
        )
    conn.execute(
        text("UPDATE manuscripts SET handling_editor_id = :e, updated_at = now() WHERE id = :m"),
        {"e": body.editor_id, "m": ms_id},
    )
    audit.record(
        conn,
        action="ms.assign_editor",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="eic",
        journal_id=ctx.journal.id,
        detail={"editor": str(body.editor_id), "previous": str(previous) if previous else None},
        ip=client_ip(request),
    )
    email = conn.execute(text("SELECT email::text FROM users WHERE id = :u"), {"u": body.editor_id}).scalar_one()
    notify_user(conn, body.editor_id, f"You were assigned as handling editor of {row.tracking_no}.")
    queue_email(
        conn,
        to_address=email,
        to_user_id=body.editor_id,
        template="editor_assigned",
        subject=f"Manuscript assigned — {row.tracking_no}",
        body=f"You have been assigned as handling editor of {row.tracking_no}. Please open the editorial portal.",
    )
    if previous and previous != body.editor_id:
        notify_user(conn, previous, f"{row.tracking_no} was reassigned to another editor.")
    conn.commit()
    return {"id": str(ms_id), "handling_editor_id": str(body.editor_id), "reassigned": previous is not None}


# ------------------------------------------------------------------ decisions
class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(None, max_length=2000)


@router.post("/manuscripts/{id}/to-decision")
def to_decision(
    request: Request,
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require("decide")),
    policy: Policy = Depends(get_policy_dep),
    body: NoteIn | None = None,  # the contract (openapi.yaml) says the body is optional
) -> dict[str, Any]:
    """The editor moves a manuscript to the decision stage without waiting for (further) reviews."""
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "IN_REVIEW", "REVISION_SUBMITTED")
    role = _acting_role(policy, ctx, row.state_s, "DECISION_PENDING")
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="DECISION_PENDING",
        actor_role=role,
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note=((body.note if body else None) or "Moved to decision by the editor").strip(),
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(ms_id), "state": "DECISION_PENDING"}


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["accept", "minor", "major", "reject"]
    letter: str = Field(min_length=20, max_length=20000)


@router.post("/manuscripts/{id}/decision")
def decide(
    request: Request,
    ms_id: MsId,
    body: DecisionIn,
    conn: Conn,
    ctx: Ctx = Depends(require("decide")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Record an editorial decision by a named editor. (When the reviewers agree, `autodecide` may already have decided.)"""
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, "DECISION_PENDING")
    target = DECISION_TARGET[body.type]
    role = _acting_role(policy, ctx, "DECISION_PENDING", target)
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state=target,
        actor_role=role,
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note=f"Decision: {body.type}",
        ip=client_ip(request),
    )
    _record_decision(conn, row, ctx, body.type, body.letter)
    deadlines = _journal_deadlines(conn, ctx, policy)
    follow = ""
    if body.type in ("minor", "major"):
        follow = f"\n\nPlease submit your revision within {deadlines[body.type]} days."
    _tell_author(
        conn,
        row,
        f"Decision on {row.tracking_no}: {target.replace('_', ' ').title()}",
        body.letter.strip() + follow,
        "decision",
    )
    state = target
    s = conn.execute(text("SELECT settings FROM journals WHERE id = :j"), {"j": ctx.journal.id}).scalar_one() or {}
    auto = {**policy.automation_defaults, **{k: bool(v) for k, v in (s.get("automation") or {}).items()}}
    if body.type == "accept" and auto.get("autoProduction"):
        transition(
            conn,
            policy,
            manuscript_id=ms_id,
            to_state="IN_PRODUCTION",
            actor_role="system",
            actor_id=None,
            journal_id=ctx.journal.id,
            note="Automatic: production started after acceptance",
        )
        state = "IN_PRODUCTION"
    conn.commit()
    return {"id": str(ms_id), "state": state, "decision": body.type}


# ------------------------------------------------------------------ revisions and rounds
class RevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response: str = Field(min_length=20, max_length=20000)


@router.post("/manuscripts/{id}/revision")
def submit_revision(
    request: Request,
    ms_id: MsId,
    body: RevisionIn,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.revise")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, view = _load(conn, ctx, policy, ms_id, lock=True)
    if view != "owner":
        raise Problem(404, "not_found", "Manuscript not found.")
    _expect_state(row, *REVISION_STATES)
    nxt = row.round + 1
    if conn.execute(
        text("SELECT 1 FROM manuscript_files WHERE manuscript_id = :m AND round = :r AND scan = 'pending' LIMIT 1"),
        {"m": ms_id, "r": nxt},
    ).first():
        raise Problem(409, "scan_pending", "A file is still being virus-scanned. Try again in a moment.")
    has = conn.execute(
        text(
            "SELECT 1 FROM manuscript_files WHERE manuscript_id = :m AND round = :r AND kind = 'manuscript' AND scan = 'clean' LIMIT 1"
        ),
        {"m": ms_id, "r": nxt},
    ).first()
    if has is None:
        raise Problem(422, "revision_file_missing", "Upload the revised manuscript first.")
    conn.execute(
        text("INSERT INTO revision_responses (manuscript_id, round, body, submitted_by) VALUES (:m, :r, :b, :u)"),
        {"m": ms_id, "r": nxt, "b": body.response.strip(), "u": ctx.user_id},
    )
    conn.execute(text("UPDATE manuscripts SET round = :r, updated_at = now() WHERE id = :m"), {"r": nxt, "m": ms_id})
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="REVISION_SUBMITTED",
        actor_role="author",
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note=f"Revision for round {nxt} submitted",
        ip=client_ip(request),
    )
    _handler(conn, row, ctx.journal.id, f"A revision of {row.tracking_no} was submitted (round {nxt}).")
    conn.commit()
    result: dict[str, Any] = {"id": str(ms_id), "state": "REVISION_SUBMITTED", "round": nxt}
    try:  # the anonymisation check runs again on the revised file; a failure here never loses the revision
        conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(ctx.journal.id)})
        tc = techcheck.run(conn, policy, request.app.state.storage, ms_id)
        conn.commit()
        result["technical_check"] = "held" if tc["hold"] else "passed"
        if tc["hold"]:
            _handler(
                conn,
                row,
                ctx.journal.id,
                f"Revision of {row.tracking_no}: technical check flagged: " + "; ".join(tc["hold"]),
            )
            conn.commit()
    except Exception:
        conn.rollback()
        log.exception("technical check of the revision failed for %s", ms_id)
        result["technical_check"] = "pending"
    return result


@router.post("/manuscripts/{id}/withdraw")
def withdraw(
    request: Request,
    ms_id: MsId,
    body: WithdrawIn,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.withdraw")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, view = _load(conn, ctx, policy, ms_id, lock=True)
    if view != "owner":
        raise Problem(404, "not_found", "Manuscript not found.")
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="WITHDRAWN",
        actor_role="author",
        actor_id=ctx.user_id,
        journal_id=ctx.journal.id,
        note="Withdrawn by the author: " + body.reason.strip(),
        ip=client_ip(request),
    )
    _handler(conn, row, ctx.journal.id, f"{row.tracking_no} was withdrawn by the author.")
    conn.commit()
    return {"id": str(ms_id), "state": "WITHDRAWN"}


# ------------------------------------------------------------------ correspondence
class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=10000)


def _thread_access(conn: Connection, ctx: Ctx, policy: Policy, ms_id: uuid.UUID) -> tuple[Any, str]:
    row, view = _load(conn, ctx, policy, ms_id)
    if view == "admin" or (view == "owner" and not _can(ctx, policy, "ms.track.own")):
        raise Problem(404, "not_found", "Manuscript not found.")
    if view == "staff" and not _can(ctx, policy, "message"):
        raise Problem(404, "not_found", "Manuscript not found.")
    return row, view


@router.get("/manuscripts/{id}/messages")
def list_messages(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "message")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, _ = _thread_access(conn, ctx, policy, ms_id)
    rows = conn.execute(
        text(
            "SELECT m.id, m.body, m.sent_at, m.sender_id, u.name FROM messages m JOIN users u ON u.id = m.sender_id "
            "WHERE m.manuscript_id = :m ORDER BY m.sent_at, m.id"
        ),
        {"m": ms_id},
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "body": r.body,
                "sent_at": r.sent_at,
                "from": "author" if r.sender_id == row.submitter_id else "editorial",
                "sender": r.name,
                "mine": r.sender_id == ctx.user_id,
            }
            for r in rows
        ]
    }


@router.post("/manuscripts/{id}/messages", status_code=201)
def send_message(
    request: Request,
    ms_id: MsId,
    body: MessageIn,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "message")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, view = _thread_access(conn, ctx, policy, ms_id)
    if row.tracking_no is None:
        raise Problem(409, "not_submitted", "Messages are available once the manuscript has been submitted.")
    sent = conn.execute(
        text("SELECT count(*) FROM messages WHERE sender_id = :u AND sent_at > now() - interval '1 hour'"),
        {"u": ctx.user_id},
    ).scalar_one()
    if sent >= MESSAGES_PER_HOUR:
        raise Problem(
            429, "rate_limited", "Too many messages; please wait before sending more.", headers={"Retry-After": "600"}
        )
    if not body.body.strip():
        raise Problem(422, "empty_message", "The message is empty.")
    mid = conn.execute(
        text("INSERT INTO messages (manuscript_id, sender_id, body) VALUES (:m, :u, :b) RETURNING id"),
        {"m": ms_id, "u": ctx.user_id, "b": body.body.strip()},
    ).scalar_one()
    if view == "owner":
        _handler(conn, row, ctx.journal.id, f"New message from the author of {row.tracking_no}.")
    else:
        _tell_author(
            conn, row, f"Message from the editorial office — {row.tracking_no}", body.body.strip(), "editorial_message"
        )
    audit.record(
        conn,
        action="correspondence.send",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="author" if view == "owner" else min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"message": str(mid)},
        ip=client_ip(request),
    )
    conn.commit()
    return {"id": str(mid)}


# ------------------------------------------------------------------ deadlines and extensions
def due_items(
    conn: Connection, row: Any, base_days: dict[str, int], now: datetime | None = None
) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    ext = {
        r.item_key: int(r.total)
        for r in conn.execute(
            text(
                "SELECT item_key, sum(days) AS total FROM deadline_extensions WHERE manuscript_id = :m GROUP BY item_key"
            ),
            {"m": row.id},
        )
    }
    out: list[dict[str, Any]] = []

    def add(key: str, label: str, owner: str, start: datetime | None, days: int) -> None:
        if start is None:
            return
        total = days + ext.get(key, 0)
        due = start + timedelta(days=total)
        out.append(
            {
                "key": key,
                "label": label,
                "owner": owner,
                "started_at": start,
                "days": total,
                "extension_days": ext.get(key, 0),
                "due_at": due,
                "overdue": now > due,
            }
        )

    state = row.state_s
    if state in ("TECHNICAL_CHECK", "EDITORIAL_SCREENING"):
        passed = (row.screening or {}).get("passed_at")
        if passed:
            add("assign", "Editor assignment", "eic", datetime.fromisoformat(passed), base_days["assign"])
        else:
            add(
                "screening",
                "Initial editorial screening",
                "editor",
                row.received_at or row.state_entered_at,
                base_days["screening"],
            )
    if state in (
        "IN_PRODUCTION",
        "PROOFING",
    ):  # the clock starts when production starts and is not reset by sending proofs
        started = conn.execute(
            text("SELECT started_at FROM production_records WHERE manuscript_id = :m"), {"m": row.id}
        ).scalar_one_or_none()
        add(
            "production",
            "Copyediting and production",
            "editor",
            started or row.state_entered_at,
            base_days["production"],
        )
    if state == "DECISION_PENDING":
        add("decision", "Final editorial decision", "editor", row.state_entered_at, base_days["decision"])
    if state == "MINOR_REVISION":
        add("revision", "Minor revision (author)", "author", row.state_entered_at, base_days["minor"])
    if state == "MAJOR_REVISION":
        add("revision", "Major revision (author)", "author", row.state_entered_at, base_days["major"])
    if state in ("REVIEWERS_INVITED", "IN_REVIEW"):
        for a in conn.execute(
            text(
                "SELECT id, status::text AS status, invited_at, accepted_at FROM review_assignments "
                "WHERE manuscript_id = :m AND round = :r AND status IN ('invited', 'accepted') ORDER BY invited_at, id"
            ),
            {"m": row.id, "r": row.round},
        ):
            if a.status == "invited":
                add(f"invite:{a.id}", "Reviewer invitation response", "reviewer", a.invited_at, base_days["invite"])
            else:
                add(f"review:{a.id}", "Review report", "reviewer", a.accepted_at, base_days["review"])
    return out


@router.get("/manuscripts/{id}/deadlines")
def deadlines(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "queue.view")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, view = _load(conn, ctx, policy, ms_id)
    if view == "admin":
        raise Problem(404, "not_found", "Manuscript not found.")
    items = due_items(conn, row, _journal_deadlines(conn, ctx, policy))
    if view == "owner":  # identity firewall: authors never see per-reviewer deadlines
        items = [i for i in items if not i["key"].startswith(("invite:", "review:"))]
    return {"items": items}


class ExtensionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(ge=1, le=60)
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/manuscripts/{id}/deadlines/{item}/extension", status_code=201)
def extend_deadline(
    request: Request,
    ms_id: MsId,
    item: str,
    body: ExtensionIn,
    conn: Conn,
    ctx: Ctx = Depends(require("extend")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    items = {i["key"]: i for i in due_items(conn, row, _journal_deadlines(conn, ctx, policy))}
    if item not in items:
        raise Problem(404, "unknown_deadline", "No such deadline is running for this manuscript.")
    if item.startswith("invite:"):
        raise Problem(409, "not_extendable", "An invitation cannot be extended; invite the reviewer again instead.")
    if items[item]["extension_days"] + body.days > MAX_EXTENSION_TOTAL_DAYS:
        raise Problem(
            409, "extension_cap", f"An item can be extended by at most {MAX_EXTENSION_TOTAL_DAYS} days in total."
        )
    conn.execute(
        text(
            "INSERT INTO deadline_extensions (manuscript_id, item_key, days, reason, granted_by) VALUES (:m, :k, :d, :r, :u)"
        ),
        {"m": ms_id, "k": item, "d": body.days, "r": body.reason.strip(), "u": ctx.user_id},
    )
    audit.record(
        conn,
        action="deadline.extend",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"item": item, "days": body.days, "reason": body.reason.strip()},
        ip=client_ip(request),
    )
    if items[item]["owner"] == "author":
        _tell_author(
            conn,
            row,
            f"Deadline extended for {row.tracking_no}",
            f"Your deadline was extended by {body.days} days. Reason: {body.reason.strip()}",
            "deadline_extended",
        )
    conn.commit()
    return {"item": item, "extension_days": items[item]["extension_days"] + body.days}
