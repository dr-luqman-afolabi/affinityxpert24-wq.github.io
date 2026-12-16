"""Automatic editorial decisions, by a fixed and published rule.

When every report of a round is in and the journal's `autoDecide` switch is on, the system decides, but only where the
reviewers agree. Everything contested, thin or unusual stays in DECISION_PENDING for a named editor:

* accept  every report says accept and the mean score is at least 3.5
* reject  every report says reject
* minor   every report says accept or minor, at least one says minor
* major   reports say accept, minor or major, at least one says major
* held    fewer than 2 reports; a reject mixed with anything else; a low-scoring accept; a round past the limit

The rule is deterministic, uses no model and no manuscript text beyond the reviewers' own comments to the author, which are
quoted in the letter. It mirrors `J.decisionPlan` in the prototype (site/js/core.js); both are tested against the same cases.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from app import audit
from app.config import get_settings
from app.mailer import queue_email
from app.policy import Policy
from app.workflow import notify_user, transition

MIN_REPORTS = 2
ACCEPT_MEAN_SCORE = 3.5
MAX_ROUND = 2
TARGET = {"accept": "ACCEPTED", "minor": "MINOR_REVISION", "major": "MAJOR_REVISION", "reject": "REJECTED"}


@dataclass(frozen=True)
class Report:
    rec: str
    scores: dict[str, int]
    comments_to_author: str


@dataclass(frozen=True)
class Plan:
    type: str | None = None
    why: str = ""
    hold: str | None = None


def plan(reports: list[Report], round_no: int) -> Plan:
    if len(reports) < MIN_REPORTS:
        return Plan(hold=f"only {len(reports)} report(s); at least {MIN_REPORTS} are needed")
    if round_no > MAX_ROUND:
        return Plan(hold=f"round {round_no} is past the automatic limit of {MAX_ROUND}")
    recs = [r.rec for r in reports]
    scores = [s for r in reports for s in r.scores.values()]
    mean = sum(scores) / len(scores) if scores else 0.0
    others = sorted({x for x in recs if x != "reject"})
    if "reject" in recs and others:
        return Plan(hold=f"the reviewers disagree (reject mixed with {', '.join(others)})")
    n = len(reports)
    if all(x == "reject" for x in recs):
        return Plan("reject", f"all {n} reports recommend rejection")
    if all(x == "accept" for x in recs):
        if mean >= ACCEPT_MEAN_SCORE:
            return Plan("accept", f"all {n} reports recommend acceptance (mean score {mean:.1f})")
        return Plan(hold=f"all recommend acceptance but the mean score is {mean:.1f}, below {ACCEPT_MEAN_SCORE}")
    if "major" in recs:
        return Plan("major", "the reports ask for at least a major revision")
    return Plan("minor", "the reports ask for a minor revision")


def letter(
    kind: str, why: str, reports: list[Report], *, journal_name: str, office: str, minor_days: int, major_days: int
) -> str:
    head = {
        "accept": f"We are pleased to accept your manuscript for publication in {journal_name}.",
        "minor": f"Your manuscript needs a minor revision before it can be accepted. Please submit your revision within {minor_days} days.",
        "major": f"Your manuscript needs a major revision before it can be considered further. Please submit your revision within {major_days} days, with a response to each point.",
        "reject": f"After peer review we are unable to publish your manuscript in {journal_name}.",
    }[kind]
    body = "\n\n".join(
        f"Reviewer {i} (recommendation: {r.rec})\n{r.comments_to_author.strip()}" for i, r in enumerate(reports, 1)
    )
    return (
        f"Dear author,\n\n{head}\n\nThis decision follows the reviewers' recommendations: {why}. It was issued automatically "
        f"under the journal's published decision rule. If you think it is wrong, write to the editorial office ({office}) "
        f"and a human editor will look at it.\n\n{body}"
    )


def enabled(policy: Policy, journal_settings: dict[str, Any] | None) -> bool:
    auto = {
        **policy.automation_defaults,
        **{k: bool(v) for k, v in ((journal_settings or {}).get("automation") or {}).items()},
    }
    return bool(auto.get("autoDecide"))


def maybe_decide(conn: Connection, policy: Policy, ms: Any, ip: str | None = None) -> str | None:
    """Called with the manuscript lock held, right after a manuscript reaches DECISION_PENDING. Returns the new state, or None if held."""
    j = conn.execute(text("SELECT name, settings FROM journals WHERE id = :j"), {"j": ms.journal_id}).one()
    if not enabled(policy, j.settings):
        return None
    rows = conn.execute(
        text(
            "SELECT rr.recommendation::text AS rec, rr.scores, rr.comments_to_author FROM review_reports rr "
            "JOIN review_assignments ra ON ra.id = rr.assignment_id WHERE ra.manuscript_id = :m AND ra.round = :r "
            "AND ra.status = 'submitted' ORDER BY ra.submitted_at, ra.id"
        ),
        {"m": ms.id, "r": ms.round},
    ).all()
    reports = [Report(r.rec, {k: int(v) for k, v in r.scores.items()}, r.comments_to_author) for r in rows]
    p = plan(reports, ms.round)
    if p.hold or p.type is None:
        audit.record(
            conn,
            action="decision.auto.held",
            entity=f"manuscript:{ms.id}",
            actor_id=None,
            actor_role="system",
            journal_id=ms.journal_id,
            detail={"why": p.hold},
        )
        _tell_handler(conn, ms, f"{ms.tracking_no} needs your decision. The automatic rule did not apply: {p.hold}.")
        return None
    deadlines = {
        **policy.default_deadlines_days,
        **{k: int(v) for k, v in ((j.settings or {}).get("deadlines") or {}).items()},
    }
    body = letter(
        p.type,
        p.why,
        reports,
        journal_name=j.name,
        office=get_settings().mail_from,
        minor_days=deadlines["minor"],
        major_days=deadlines["major"],
    )
    target = TARGET[p.type]
    transition(
        conn,
        policy,
        manuscript_id=ms.id,
        to_state=target,
        actor_role="system",
        actor_id=None,
        journal_id=ms.journal_id,
        note=f"Automatic decision: {p.type} ({p.why})",
        ip=ip,
    )
    conn.execute(
        text(
            "INSERT INTO editorial_decisions (manuscript_id, round, type, letter, decided_by, automatic) "
            "VALUES (:m, :r, CAST(:t AS decision_type), :l, NULL, true)"
        ),
        {"m": ms.id, "r": ms.round, "t": p.type, "l": body},
    )
    audit.record(
        conn,
        action="decision.auto",
        entity=f"manuscript:{ms.id}",
        actor_id=None,
        actor_role="system",
        journal_id=ms.journal_id,
        detail={"type": p.type, "why": p.why, "reports": len(reports)},
        ip=ip,
    )
    author = conn.execute(
        text(
            "SELECT u.id, u.email::text AS email FROM users u JOIN manuscripts m ON m.submitter_id = u.id WHERE m.id = :m"
        ),
        {"m": ms.id},
    ).one()
    subject = f"Decision on {ms.tracking_no}: {target.replace('_', ' ').title()}"
    notify_user(conn, author.id, subject)
    queue_email(conn, to_address=author.email, to_user_id=author.id, template="decision", subject=subject, body=body)
    _tell_handler(conn, ms, f"{ms.tracking_no} was decided automatically: {p.type} because {p.why}.")
    state = target
    if p.type == "accept" and bool(
        {
            **policy.automation_defaults,
            **{k: bool(v) for k, v in ((j.settings or {}).get("automation") or {}).items()},
        }.get("autoProduction")
    ):
        transition(
            conn,
            policy,
            manuscript_id=ms.id,
            to_state="IN_PRODUCTION",
            actor_role="system",
            actor_id=None,
            journal_id=ms.journal_id,
            note="Automatic: production started after acceptance",
            ip=ip,
        )
        state = "IN_PRODUCTION"
    return state


def _tell_handler(conn: Connection, ms: Any, message: str) -> None:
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
