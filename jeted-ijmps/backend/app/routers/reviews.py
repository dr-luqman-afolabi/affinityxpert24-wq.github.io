"""B4: peer review — reviewer matching, invitations (emailed one-use tokens), accept/decline, the reviewer's own portal,
anonymised file access, reports, and the automatic hand-over to the editor when the reports are in.

Identity firewall (double-blind), enforced here AND in the database (migration 0006, 0004):
* reviewers see title, abstract, keywords and the anonymised reviewer copy — never authors, affiliations, funding, originals or each other;
* authors see neither who reviewed nor when; they receive the anonymised comments only once an editorial decision exists;
* the confidential note to the editor is visible to editors and the EiC only;
* audit rows of reviewer actions carry the reviewer's identity only for viewers who hold `identity.reviewer`.
Editorial judgement stays human: the system only performs the mechanical hand-overs the policy allows
(REVIEWERS_INVITED -> IN_REVIEW once reviewers are confirmed; IN_REVIEW -> DECISION_PENDING once every report is in).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi import Path as PathParam
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app import ai, audit, autodecide
from app.config import Settings
from app.deps import (
    Ctx,
    Journal,
    _check_csrf,
    client_ip,
    get_conn,
    get_journal,
    get_policy_dep,
    get_settings_dep,
    load_ctx,
    require,
    throttle_fail,
    throttle_locked,
)
from app.errors import Problem
from app.mailer import queue_email
from app.policy import Policy
from app.routers.editorial import (
    _acting_role,
    _expect_state,
    _norm,
    _staff_manuscript,
    editor_conflicts,
)
from app.routers.manuscripts import MsId, _content_disposition
from app.security import new_token, token_hash
from app.workflow import notify_user, transition

log = logging.getLogger("jeted.reviews")
router = APIRouter(tags=["peer-review"])
Conn = Annotated[Connection, Depends(get_conn)]
AssignId = Annotated[uuid.UUID, PathParam(alias="id")]

INVITE_STATES = ("EDITOR_ASSIGNED", "REVISION_SUBMITTED", "REVIEWERS_INVITED", "IN_REVIEW")
RECOMMENDATIONS = ("accept", "minor", "major", "reject")
SUGGESTIONS_LIMIT = 10


# ------------------------------------------------------------------ models
class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer_id: uuid.UUID


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=1000)


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=10, max_length=200)


class RespondIn(TokenIn):
    accept: bool
    reason: str | None = Field(None, max_length=1000)


class Scores(BaseModel):
    model_config = ConfigDict(extra="forbid")
    originality: int = Field(ge=1, le=5)
    methodology: int = Field(ge=1, le=5)
    significance: int = Field(ge=1, le=5)
    clarity: int = Field(ge=1, le=5)


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scores: Scores
    comments_to_author: str = Field(min_length=20, max_length=20000)
    comments_to_editor: str | None = Field(None, max_length=10000)
    recommendation: Literal["accept", "minor", "major", "reject"]


# ------------------------------------------------------------------ shared helpers
def _terminal(policy: Policy) -> list[str]:
    return sorted(policy.terminal_states)


def reviewer_workload(conn: Connection, policy: Policy, reviewer_id: uuid.UUID) -> int:
    """Reviews the person is currently committed to: accepted, or invited and not yet expired, on live manuscripts."""
    return int(
        conn.execute(
            text(
                "SELECT count(*) FROM review_assignments ra JOIN manuscripts m ON m.id = ra.manuscript_id "
                "WHERE ra.reviewer_id = :r AND m.state::text <> ALL(:t) "
                "AND (ra.status = 'accepted' OR (ra.status = 'invited' AND ra.invite_expires_at > now()))"
            ),
            {"r": reviewer_id, "t": _terminal(policy)},
        ).scalar_one()
    )


def _cap(policy: Policy, max_active: int) -> int:
    return min(int(max_active), int(policy.raw["limits"]["reviewer_active_cap"]))  # type: ignore[index]


def reviewer_conflicts(
    conn: Connection, row: Any, candidate: uuid.UUID, handling_editor: uuid.UUID | None
) -> list[str]:
    """Reasons this person must not review this manuscript (empty = none found; a person still judges)."""
    reasons = editor_conflicts(conn, row.id, row.submitter_id, candidate)
    reasons = [r for r in reasons if r != "is a reviewer of this manuscript"]  # that one is reported as already_invited
    if handling_editor is not None and candidate == handling_editor:
        reasons.append("is the handling editor of this manuscript")
    cand = conn.execute(text("SELECT name, email::text AS email FROM users WHERE id = :u"), {"u": candidate}).one()
    excluded = _norm(row.excluded_reviewers)
    if excluded and (_norm(cand.name) in excluded or _norm(cand.email) in excluded):
        reasons.append("the author asked that this person not be invited")
    return reasons


def _journal_days(conn: Connection, journal_id: uuid.UUID, policy: Policy) -> dict[str, int]:
    s = conn.execute(text("SELECT settings FROM journals WHERE id = :j"), {"j": journal_id}).scalar_one() or {}
    return {**policy.default_deadlines_days, **{k: int(v) for k, v in (s.get("deadlines") or {}).items()}}


def _lock_manuscript(conn: Connection, manuscript_id: uuid.UUID) -> Any:
    """Every review action locks the MANUSCRIPT row first (then the assignment), so concurrent actions cannot deadlock."""
    return conn.execute(
        text(
            "SELECT id, tracking_no, state::text AS state_s, round, handling_editor_id, submitter_id, journal_id "
            "FROM manuscripts WHERE id = :m FOR UPDATE"
        ),
        {"m": manuscript_id},
    ).one()


def _notify_handler(conn: Connection, ms: Any, message: str, *, email_subject: str | None = None) -> None:
    targets = [ms.handling_editor_id] if ms.handling_editor_id else []
    if not targets:
        targets = [
            r[0]
            for r in conn.execute(
                text("SELECT user_id FROM journal_roles WHERE journal_id = :j AND role = 'eic'"), {"j": ms.journal_id}
            )
        ]
    for uid in targets:
        notify_user(conn, uid, message)
        if email_subject:
            addr = conn.execute(text("SELECT email::text FROM users WHERE id = :u"), {"u": uid}).scalar_one()
            queue_email(
                conn, to_address=addr, to_user_id=uid, template="review_update", subject=email_subject, body=message
            )


def reconcile(
    conn: Connection, policy: Policy, manuscript_id: uuid.UUID, ip: str | None = None, now: datetime | None = None
) -> None:
    """Sweep expired invitations, then perform the mechanical hand-overs the policy allows. Idempotent.

    The caller already holds the manuscript lock. REVIEWERS_INVITED -> IN_REVIEW when two reviewers are confirmed (or nobody is
    pending and at least one is); IN_REVIEW -> DECISION_PENDING when every report is in. Never records a decision.
    """
    ms = conn.execute(
        text(
            "SELECT id, tracking_no, state::text AS state_s, round, handling_editor_id, journal_id FROM manuscripts WHERE id = :m"
        ),
        {"m": manuscript_id},
    ).one()
    expired = conn.execute(
        text(
            "UPDATE review_assignments SET status = 'expired' WHERE manuscript_id = :m AND round = :r "
            "AND status = 'invited' AND invite_expires_at <= COALESCE(:now, now()) RETURNING id"
        ),
        {"m": manuscript_id, "r": ms.round, "now": now},
    ).all()
    if expired:
        ids = [e.id for e in expired]
        conn.execute(
            text("UPDATE email_tokens SET used_at = now() WHERE assignment_id = ANY(:i) AND used_at IS NULL"),
            {"i": ids},
        )
        for e in expired:
            audit.record(
                conn,
                action="review.expire",
                entity=f"review:{e.id}",
                actor_id=None,
                actor_role="system",
                journal_id=ms.journal_id,
                detail={"manuscript": str(manuscript_id)},
            )
        _notify_handler(conn, ms, f"{len(ids)} reviewer invitation(s) for {ms.tracking_no} expired without an answer.")
    c = conn.execute(
        text(
            "SELECT count(*) FILTER (WHERE status = 'accepted') AS open, count(*) FILTER (WHERE status = 'invited') AS pend, "
            "count(*) FILTER (WHERE status = 'submitted') AS sub FROM review_assignments WHERE manuscript_id = :m AND round = :r"
        ),
        {"m": manuscript_id, "r": ms.round},
    ).one()
    confirmed, state = c.open + c.sub, ms.state_s
    if state == "REVIEWERS_INVITED" and (confirmed >= 2 or (c.pend == 0 and confirmed >= 1)):
        transition(
            conn,
            policy,
            manuscript_id=manuscript_id,
            to_state="IN_REVIEW",
            actor_role="system",
            actor_id=None,
            journal_id=ms.journal_id,
            note="Reviewers confirmed",
            ip=ip,
        )
        state = "IN_REVIEW"
    if state == "IN_REVIEW" and c.open == 0 and c.pend == 0 and c.sub >= 1:
        transition(
            conn,
            policy,
            manuscript_id=manuscript_id,
            to_state="DECISION_PENDING",
            actor_role="system",
            actor_id=None,
            journal_id=ms.journal_id,
            note="All reports received",
            ip=ip,
        )
        _notify_handler(
            conn,
            ms,
            f"All reviewer reports for {ms.tracking_no} are in. It is ready for your decision.",
            email_subject=f"Ready for decision — {ms.tracking_no}",
        )
        autodecide.maybe_decide(conn, policy, ms, ip)


# ------------------------------------------------------------------ editor side
@router.get("/manuscripts/{id}/reviewer-suggestions")
def reviewer_suggestions(
    request: Request,
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Advisory ranking by keyword overlap (a local, deterministic rule — no external service, no manuscript text leaves the system).

    Conflicts and workload are shown next to every candidate; the editor decides, and the invitation re-checks everything.
    """
    row = _staff_manuscript(conn, ctx, policy, ms_id, lock=False)
    wanted = {k.strip().lower() for k in [*(row.keywords or []), row.subject or ""] if k and k.strip()}
    cands = conn.execute(
        text(
            "SELECT u.id, u.name, u.affiliation, p.keywords, p.available, p.max_active, p.cooldown_until "
            "FROM journal_roles jr JOIN users u ON u.id = jr.user_id AND u.status = 'active' "
            "LEFT JOIN reviewer_profiles p ON p.user_id = u.id WHERE jr.journal_id = :j AND jr.role = 'reviewer'"
        ),
        {"j": ctx.journal.id},
    ).all()
    out: list[dict[str, Any]] = []
    for c in cands:
        mine = {k.strip().lower() for k in (c.keywords or []) if k.strip()}
        matched = sorted(wanted & mine)
        conflicts = reviewer_conflicts(conn, row, c.id, row.handling_editor_id)
        load, cap = reviewer_workload(conn, policy, c.id), _cap(policy, c.max_active if c.max_active is not None else 3)
        out.append(
            {
                "reviewer_id": str(c.id),
                "name": c.name,
                "affiliation": c.affiliation,
                "matched_keywords": matched,
                "score": len(matched),
                "conflicts": conflicts,
                "active_reviews": load,
                "cap": cap,
                "available": (c.available is not False)
                and not (c.cooldown_until and c.cooldown_until > datetime.now(UTC).date())
                and load < cap,
            }
        )
    out.sort(key=lambda x: (bool(x["conflicts"]), not x["available"], -x["score"], x["active_reviews"], x["name"]))
    ai.log_invocation(
        conn,
        purpose="reviewer_matching",
        model="keyword-overlap-v1",
        external=False,
        data_class="derived",
        journal_id=ctx.journal.id,
        manuscript_id=ms_id,
        actor_id=ctx.user_id,
        result={"candidates": len(out)},
    )
    audit.record(
        conn,
        action="ai.invoke",
        entity=f"manuscript:{ms_id}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"purpose": "reviewer_matching", "model": "keyword-overlap-v1", "external": False},
        ip=client_ip(request),
    )
    conn.commit()
    return {"model": "keyword-overlap-v1", "advisory": True, "candidates": out[:SUGGESTIONS_LIMIT]}


@router.post("/manuscripts/{id}/invitations", status_code=201)
def invite_reviewer(
    request: Request,
    ms_id: MsId,
    body: InviteIn,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    _expect_state(row, *INVITE_STATES)
    cand = conn.execute(
        text(
            "SELECT u.id, u.name, u.email::text AS email FROM users u JOIN journal_roles jr ON jr.user_id = u.id "
            "WHERE u.id = :u AND u.status = 'active' AND jr.journal_id = :j AND jr.role = 'reviewer'"
        ),
        {"u": body.reviewer_id, "j": ctx.journal.id},
    ).first()
    if cand is None:
        raise Problem(422, "not_a_reviewer", "That person is not an active reviewer of this journal.")
    # Serialise every invitation of this person: the workload check below must see the others' invitations.
    conn.execute(
        text("INSERT INTO reviewer_profiles (user_id) VALUES (:u) ON CONFLICT DO NOTHING"), {"u": body.reviewer_id}
    )
    prof = conn.execute(
        text("SELECT available, max_active, cooldown_until FROM reviewer_profiles WHERE user_id = :u FOR UPDATE"),
        {"u": body.reviewer_id},
    ).one()
    reasons = reviewer_conflicts(conn, row, body.reviewer_id, row.handling_editor_id)
    if body.reviewer_id == ctx.user_id:
        reasons.append("is the person sending the invitation")
    if reasons:
        raise Problem(409, "conflict_of_interest", "Conflict of interest: choose another reviewer.", reasons=reasons)
    if conn.execute(
        text(
            "SELECT 1 FROM review_assignments WHERE manuscript_id = :m AND round = :r AND reviewer_id = :u "
            "AND status IN ('invited', 'accepted', 'submitted')"
        ),
        {"m": ms_id, "r": row.round, "u": body.reviewer_id},
    ).first():
        raise Problem(409, "already_invited", "This reviewer has already been invited in this round.")
    unavailable: list[str] = []
    if prof.available is False:
        unavailable.append("has marked themselves unavailable")
    if prof.cooldown_until and prof.cooldown_until > datetime.now(UTC).date():
        unavailable.append(f"is resting until {prof.cooldown_until.isoformat()}")
    load, cap = reviewer_workload(conn, policy, body.reviewer_id), _cap(policy, prof.max_active)
    if load >= cap:
        unavailable.append(f"already has {load} active reviews (limit {cap})")
    if unavailable:
        raise Problem(409, "reviewer_unavailable", "This reviewer cannot take another review.", reasons=unavailable)
    if (
        conn.execute(
            text(
                "SELECT 1 FROM manuscript_files WHERE manuscript_id = :m AND kind = 'reviewer_copy' AND reviewer_visible "
                "AND scan = 'clean' LIMIT 1"
            ),
            {"m": ms_id},
        ).first()
        is None
    ):
        raise Problem(409, "no_reviewer_copy", "There is no clean anonymised copy to send to a reviewer yet.")
    days = _journal_days(conn, ctx.journal.id, policy)
    expires = datetime.now(UTC) + timedelta(days=days["invite"])
    try:
        aid = conn.execute(
            text(
                "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, invited_by, invite_expires_at) "
                "VALUES (:m, :r, :u, :by, :e) RETURNING id"
            ),
            {"m": ms_id, "r": row.round, "u": body.reviewer_id, "by": ctx.user_id, "e": expires},
        ).scalar_one()
    except IntegrityError as exc:  # a concurrent identical invitation, or a conflict the database caught first
        conn.rollback()
        sqlstate = getattr(exc.orig, "sqlstate", "")
        if sqlstate == "23505":
            raise Problem(409, "already_invited", "This reviewer has already been invited in this round.") from exc
        raise Problem(409, "conflict_of_interest", "Conflict of interest: choose another reviewer.") from exc
    token = new_token()
    conn.execute(
        text(
            "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at, assignment_id) "
            "VALUES (:h, :u, 'review_invite', :e, :a)"
        ),
        {"h": token_hash(token), "u": body.reviewer_id, "e": expires, "a": aid},
    )
    if row.state_s in ("EDITOR_ASSIGNED", "REVISION_SUBMITTED"):
        transition(
            conn,
            policy,
            manuscript_id=ms_id,
            to_state="REVIEWERS_INVITED",
            actor_role=_acting_role(policy, ctx, row.state_s, "REVIEWERS_INVITED"),
            actor_id=ctx.user_id,
            journal_id=ctx.journal.id,
            note="First reviewer invited" if row.state_s == "EDITOR_ASSIGNED" else "Re-review: reviewer invited",
            ip=client_ip(request),
        )
    audit.record(
        conn,
        action="review.invite",
        entity=f"review:{aid}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"manuscript": str(ms_id), "round": row.round},  # the reviewer's identity is NOT in the audit text
        ip=client_ip(request),
    )
    link = f"{settings.public_base_url}/review/respond?token={token}"
    queue_email(
        conn,
        to_address=cand.email,
        to_user_id=cand.id,
        template="review_invitation",
        subject=f"Invitation to review a manuscript — {ctx.journal.code}",
        body=(
            f'You are invited to review "{row.title}" for {ctx.journal.code} (round {row.round}).\n'
            f"Please answer by {expires.date().isoformat()}; if you accept you will have {days['review']} days.\n"
            f"Open this personal link to read the abstract and accept or decline (declining needs no sign-in):\n{link}"
        ),
    )
    conn.commit()
    return {
        "assignment_id": str(aid),
        "state": "REVIEWERS_INVITED" if row.state_s in ("EDITOR_ASSIGNED", "REVISION_SUBMITTED") else row.state_s,
        "invite_expires_at": expires,
    }


@router.get("/manuscripts/{id}/reviews")
def list_reviews(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require("identity.reviewer")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Editors and the EiC: every reviewer, status and report of this manuscript — including the confidential note."""
    _staff_manuscript(conn, ctx, policy, ms_id, lock=False)
    rows = conn.execute(
        text(
            "SELECT ra.id, ra.round, ra.status::text AS status, ra.invited_at, ra.invite_expires_at, ra.accepted_at, "
            "ra.responded_at, ra.due_at, ra.submitted_at, ra.decline_reason, ra.cancel_reason, ra.cancelled_at, "
            "u.id AS uid, u.name, u.affiliation, rr.scores, rr.comments_to_author, rr.comments_to_editor, rr.recommendation::text AS rec "
            "FROM review_assignments ra JOIN users u ON u.id = ra.reviewer_id "
            "LEFT JOIN review_reports rr ON rr.assignment_id = ra.id WHERE ra.manuscript_id = :m ORDER BY ra.round, ra.invited_at, ra.id"
        ),
        {"m": ms_id},
    ).all()
    items = []
    for r in rows:
        item: dict[str, Any] = {
            "assignment_id": str(r.id),
            "round": r.round,
            "status": r.status,
            "reviewer": {"id": str(r.uid), "name": r.name, "affiliation": r.affiliation},
            "invited_at": r.invited_at,
            "invite_expires_at": r.invite_expires_at,
            "accepted_at": r.accepted_at,
            "due_at": r.due_at,
            "submitted_at": r.submitted_at,
            "decline_reason": r.decline_reason,
            "cancel_reason": r.cancel_reason,
        }
        if r.status == "submitted":
            item["report"] = {
                "scores": r.scores,
                "comments_to_author": r.comments_to_author,
                "comments_to_editor": r.comments_to_editor,
                "recommendation": r.rec,
            }
        items.append(item)
    return {"items": items}


@router.post("/manuscripts/{id}/invitations/{aid}/cancel")
def cancel_invitation(
    request: Request,
    ms_id: MsId,
    aid: uuid.UUID,
    body: CancelIn,
    conn: Conn,
    ctx: Ctx = Depends(require("invite")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row = _staff_manuscript(conn, ctx, policy, ms_id)
    a = conn.execute(
        text(
            "SELECT id, status::text AS status, reviewer_id FROM review_assignments WHERE id = :a AND manuscript_id = :m FOR UPDATE"
        ),
        {"a": aid, "m": ms_id},
    ).first()
    if a is None:
        raise Problem(404, "not_found", "Invitation not found.")
    if a.status not in ("invited", "accepted"):
        raise Problem(409, "not_open", f"This review is already {a.status}.", review_status=a.status)
    conn.execute(
        text(
            "UPDATE review_assignments SET status = 'cancelled', cancelled_at = now(), cancel_reason = :r WHERE id = :a"
        ),
        {"a": aid, "r": body.reason.strip()},
    )
    conn.execute(
        text("UPDATE email_tokens SET used_at = now() WHERE assignment_id = :a AND used_at IS NULL"), {"a": aid}
    )
    audit.record(
        conn,
        action="review.cancel",
        entity=f"review:{aid}",
        actor_id=ctx.user_id,
        actor_role=min(ctx.roles),
        journal_id=ctx.journal.id,
        detail={"manuscript": str(ms_id), "round": row.round},
        ip=client_ip(request),
    )
    notify_user(conn, a.reviewer_id, f"A review request for {row.tracking_no} was withdrawn by the editor.")
    reconcile(conn, policy, ms_id, client_ip(request))
    conn.commit()
    return {"assignment_id": str(aid), "status": "cancelled"}


# ------------------------------------------------------------------ invitation links (no sign-in needed to look or to decline)
def _bad_token_gate(conn: Connection, request: Request) -> str:
    key = f"revtok:{client_ip(request)}"
    if (wait := throttle_locked(conn, [key])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    return key


def _invalid(conn: Connection, key: str) -> Problem:
    throttle_fail(conn, key, limit=20, base=60, cap=900, window=900)
    conn.commit()  # the failure counts even though the request fails
    return Problem(400, "invalid_token", "This link is invalid, has expired or was already used.")


def _open_invitation(conn: Connection, token: str, journal: Journal) -> Any:
    return conn.execute(
        text(
            "SELECT t.user_id, t.assignment_id, ra.manuscript_id, ra.round, ra.invite_expires_at, "
            "m.title, m.abstract, m.keywords, m.subject, m.tracking_no, m.state::text AS state_s "
            "FROM email_tokens t JOIN review_assignments ra ON ra.id = t.assignment_id "
            "JOIN manuscripts m ON m.id = ra.manuscript_id "
            "WHERE t.token_hash = :h AND t.purpose = 'review_invite' AND t.used_at IS NULL AND t.expires_at > now() "
            "AND ra.status = 'invited' AND ra.invite_expires_at > now() AND m.journal_id = :j"
        ),
        {"h": token_hash(token), "j": journal.id},
    ).first()


@router.post("/reviews/invitations/preview")
def preview_invitation(
    body: TokenIn,
    request: Request,
    conn: Conn,
    journal: Journal = Depends(get_journal),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """What the reviewer may see BEFORE deciding: title, abstract, keywords. No authors, no files."""
    key = _bad_token_gate(conn, request)
    inv = _open_invitation(conn, body.token, journal)
    if inv is None:
        raise _invalid(conn, key)
    days = _journal_days(conn, journal.id, policy)
    return {
        "journal": journal.code,
        "tracking_no": inv.tracking_no,
        "round": inv.round,
        "title": inv.title,
        "abstract": inv.abstract,
        "keywords": inv.keywords,
        "subject": inv.subject,
        "respond_by": inv.invite_expires_at,
        "review_days": days["review"],
    }


@router.post("/reviews/invitations/respond")
def respond_invitation(
    body: RespondIn,
    request: Request,
    conn: Conn,
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    """Decline works from the emailed link alone. Accepting also needs the invited person to be signed in (they must then open files)."""
    ip = client_ip(request)
    key = _bad_token_gate(conn, request)
    inv = _open_invitation(conn, body.token, journal)
    if inv is None:
        raise _invalid(conn, key)
    if body.accept:
        ctx = load_ctx(request, conn, settings, policy, journal)
        if ctx is None:
            raise Problem(
                401,
                "login_required",
                "Sign in with the account this invitation was sent to, then accept. (The link stays valid.)",
            )
        _check_csrf(request, ctx, settings)
        if ctx.state != "ok":
            raise Problem(403, ctx.state, "Complete multi-factor authentication first.")
        if ctx.user_id != inv.user_id:
            raise Problem(403, "wrong_account", "This invitation was sent to a different account.")
    ms = _lock_manuscript(conn, inv.manuscript_id)  # manuscript first, then the assignment
    used = conn.execute(
        text(
            "UPDATE email_tokens SET used_at = now() WHERE token_hash = :h AND used_at IS NULL AND expires_at > now() RETURNING 1"
        ),
        {"h": token_hash(body.token)},
    ).first()
    a = conn.execute(
        text(
            "SELECT id FROM review_assignments WHERE id = :a AND status = 'invited' AND invite_expires_at > now() FOR UPDATE"
        ),
        {"a": inv.assignment_id},
    ).first()
    if used is None or a is None:
        conn.rollback()
        conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(journal.id)})
        raise _invalid(conn, key)
    if body.accept:
        days = _journal_days(conn, journal.id, policy)
        due = datetime.now(UTC) + timedelta(days=days["review"])
        conn.execute(
            text(
                "UPDATE review_assignments SET status = 'accepted', accepted_at = now(), responded_at = now(), due_at = :d WHERE id = :a"
            ),
            {"a": inv.assignment_id, "d": due},
        )
    else:
        reason = (body.reason or "").strip() or None
        conn.execute(
            text(
                "UPDATE review_assignments SET status = 'declined', responded_at = now(), decline_reason = :r WHERE id = :a"
            ),
            {"a": inv.assignment_id, "r": reason},
        )
    audit.record(
        conn,
        action="review.accept" if body.accept else "review.decline",
        entity=f"review:{inv.assignment_id}",
        actor_id=inv.user_id,
        actor_role="reviewer",
        journal_id=journal.id,
        detail={"manuscript": str(inv.manuscript_id), "round": inv.round},
        ip=ip,
    )
    if body.accept:
        _notify_handler(conn, ms, f"A reviewer accepted the invitation for {ms.tracking_no}.")
    else:
        _notify_handler(
            conn,
            ms,
            f"A reviewer declined the invitation for {ms.tracking_no}. Please invite the next candidate.",
            email_subject=f"Reviewer declined — {ms.tracking_no}",
        )
    reconcile(conn, policy, inv.manuscript_id, ip)
    conn.commit()
    out: dict[str, Any] = {"status": "accepted" if body.accept else "declined", "assignment_id": str(inv.assignment_id)}
    if body.accept:
        out["due_at"] = due
    return out


# ------------------------------------------------------------------ the reviewer's own portal
def _own_assignment(conn: Connection, ctx: Ctx, assignment_id: uuid.UUID) -> Any:
    row = conn.execute(
        text(
            "SELECT ra.id, ra.manuscript_id, ra.round, ra.status::text AS status, ra.invite_expires_at, ra.accepted_at, ra.due_at, "
            "ra.submitted_at, m.title, m.abstract, m.keywords, m.subject, m.tracking_no, m.state::text AS state_s "
            "FROM review_assignments ra JOIN manuscripts m ON m.id = ra.manuscript_id "
            "WHERE ra.id = :a AND ra.reviewer_id = :u AND m.journal_id = :j"
        ),
        {"a": assignment_id, "u": ctx.user_id, "j": ctx.journal.id},
    ).first()
    if row is None:
        raise Problem(404, "not_found", "Review assignment not found.")
    return row


def _effective_due(conn: Connection, a: Any) -> datetime | None:
    if a.due_at is None:
        return None
    ext = conn.execute(
        text("SELECT coalesce(sum(days), 0) FROM deadline_extensions WHERE manuscript_id = :m AND item_key = :k"),
        {"m": a.manuscript_id, "k": f"review:{a.id}"},
    ).scalar_one()
    return a.due_at + timedelta(days=int(ext))  # type: ignore[no-any-return]


@router.get("/reviews/assignments")
def my_assignments(conn: Conn, ctx: Ctx = Depends(require("review.respond"))) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT ra.id, ra.manuscript_id, ra.round, ra.status::text AS status, ra.invite_expires_at, ra.accepted_at, ra.due_at, "
            "ra.submitted_at, m.title, m.tracking_no FROM review_assignments ra JOIN manuscripts m ON m.id = ra.manuscript_id "
            "WHERE ra.reviewer_id = :u AND m.journal_id = :j ORDER BY ra.invited_at DESC, ra.id LIMIT 200"
        ),
        {"u": ctx.user_id, "j": ctx.journal.id},
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "tracking_no": r.tracking_no,
                "title": r.title,
                "round": r.round,
                "status": r.status,
                "invite_expires_at": r.invite_expires_at,
                "due_at": _effective_due(conn, r),
                "submitted_at": r.submitted_at,
            }
            for r in rows
        ]
    }


@router.get("/reviews/{id}")
def my_assignment(ms_id: AssignId, conn: Conn, ctx: Ctx = Depends(require("ms.view.assigned"))) -> dict[str, Any]:
    a = _own_assignment(conn, ctx, ms_id)
    out: dict[str, Any] = {
        "id": str(a.id),
        "tracking_no": a.tracking_no,
        "round": a.round,
        "status": a.status,
        "title": a.title,
        "abstract": a.abstract,
        "keywords": a.keywords,
        "subject": a.subject,
        "invite_expires_at": a.invite_expires_at,
        "due_at": _effective_due(conn, a),
        "files": [],
    }
    if a.status in ("accepted", "submitted"):
        out["files"] = [
            {"id": str(f.id), "name": f.original_name, "size_bytes": f.size_bytes, "version": f.version}
            for f in conn.execute(
                text(
                    "SELECT id, original_name, size_bytes, version FROM manuscript_files WHERE manuscript_id = :m "
                    "AND kind = 'reviewer_copy' AND reviewer_visible AND scan = 'clean' ORDER BY version, id"
                ),
                {"m": a.manuscript_id},
            )
        ]
    if a.status == "submitted":
        r = conn.execute(
            text(
                "SELECT scores, comments_to_author, comments_to_editor, recommendation::text AS rec, submitted_at "
                "FROM review_reports WHERE assignment_id = :a"
            ),
            {"a": a.id},
        ).one()
        out["report"] = {
            "scores": r.scores,
            "comments_to_author": r.comments_to_author,
            "comments_to_editor": r.comments_to_editor,
            "recommendation": r.rec,
            "submitted_at": r.submitted_at,
        }
    return out


@router.get("/reviews/{id}/files/{file_id}/download")
def download_reviewer_copy(
    request: Request,
    ms_id: AssignId,
    file_id: uuid.UUID,
    conn: Conn,
    ctx: Ctx = Depends(require("ms.view.assigned")),
) -> StreamingResponse:
    a = _own_assignment(conn, ctx, ms_id)
    f = (
        conn.execute(
            text(
                "SELECT id, original_name, storage_key, size_bytes FROM manuscript_files WHERE id = :f AND manuscript_id = :m "
                "AND kind = 'reviewer_copy' AND reviewer_visible AND scan = 'clean'"
            ),
            {"f": file_id, "m": a.manuscript_id},
        ).first()
        if a.status in ("accepted", "submitted")  # declined / expired / cancelled assignments lose access at once
        else None
    )
    if f is None:
        raise Problem(404, "not_found", "File not found.")
    audit.record(
        conn,
        action="file.download",
        entity=f"file:{file_id}",
        actor_id=ctx.user_id,
        actor_role="reviewer",
        journal_id=ctx.journal.id,
        detail={"manuscript": str(a.manuscript_id), "kind": "reviewer_copy"},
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


@router.post("/reviews/{id}/report", status_code=201)
def submit_report(
    request: Request,
    ms_id: AssignId,
    body: ReportIn,
    conn: Conn,
    ctx: Ctx = Depends(require("review.submit")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    first = _own_assignment(conn, ctx, ms_id)
    ms = _lock_manuscript(conn, first.manuscript_id)  # manuscript first, then the assignment
    a = conn.execute(
        text("SELECT id, status::text AS status, round FROM review_assignments WHERE id = :a FOR UPDATE"), {"a": ms_id}
    ).one()
    if a.status == "submitted":
        raise Problem(409, "already_submitted", "A report has already been submitted for this assignment.")
    if a.status == "invited":
        raise Problem(409, "not_accepted", "Accept the invitation before submitting a report.")
    if a.status != "accepted":
        raise Problem(409, "not_open", f"This review is {a.status}.", review_status=a.status)
    if ms.state_s not in ("REVIEWERS_INVITED", "IN_REVIEW") or a.round != ms.round:
        raise Problem(409, "review_closed", "This manuscript is no longer open for review reports.", state=ms.state_s)
    if len(body.comments_to_author.strip()) < 20:
        raise Problem(422, "comment_too_short", "Comments to the author need at least a few sentences.")
    conn.execute(
        text("UPDATE review_assignments SET status = 'submitted', submitted_at = now() WHERE id = :a"), {"a": ms_id}
    )
    conn.execute(
        text(
            "INSERT INTO review_reports (assignment_id, scores, comments_to_author, comments_to_editor, recommendation) "
            "VALUES (:a, CAST(:s AS jsonb), :ca, :ce, CAST(:r AS decision_type))"
        ),
        {
            "a": ms_id,
            "s": body.scores.model_dump_json(),
            "ca": body.comments_to_author.strip(),
            "ce": (body.comments_to_editor or "").strip() or None,
            "r": body.recommendation,
        },
    )
    audit.record(
        conn,
        action="review.submit",
        entity=f"review:{ms_id}",
        actor_id=ctx.user_id,
        actor_role="reviewer",
        journal_id=ctx.journal.id,
        detail={"manuscript": str(ms.id), "round": a.round},  # no scores, no recommendation, no text
        ip=client_ip(request),
    )
    _notify_handler(conn, ms, f"A review report was submitted for {ms.tracking_no}.")
    reconcile(conn, policy, ms.id, client_ip(request))
    conn.commit()
    return {"assignment_id": str(ms_id), "status": "submitted"}


__all__ = ["reconcile", "reviewer_conflicts", "reviewer_workload", "router"]
