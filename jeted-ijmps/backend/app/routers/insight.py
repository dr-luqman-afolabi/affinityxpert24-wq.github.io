"""B5: what people see about progress — the seven-step tracker, the notification inbox, operational analytics, public statistics.

Rules that matter here:
* The tracker and the deadlines an author sees never contain a reviewer's identity, name, or per-reviewer date (counts only).
* Public statistics go through `statsafe`: no count below 5, no rate built from one, no total that gives a hidden cell away.
* Analytics are exact (not suppressed) but role-scoped: an editor sees their own manuscripts, the Editor-in-Chief and the
  administrator see the journal. Nobody gets manuscript content, titles, authors or reviewer names from this module.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import Connection, text

from app.deps import Ctx, Journal, get_conn, get_journal, get_policy_dep, require, require_any, require_session
from app.errors import Problem
from app.policy import Policy
from app.routers.editorial import _journal_deadlines, due_items
from app.routers.manuscripts import MsId, _load
from app.statsafe import K, derived, suppress_table

router = APIRouter(tags=["insight"])
Conn = Annotated[Connection, Depends(get_conn)]

STEPS = (
    "Submission received",
    "Initial screening completed",
    "Editor assigned",
    "Reviewers invited",
    "Peer review",
    "Editorial decision",
    "Publication",
)
# how many of the seven steps are finished in each state (the prototype's table; PRD §4.2)
DONE = {
    "DRAFT": 0,
    "SUBMITTED": 1,
    "TECHNICAL_CHECK": 1,
    "EDITORIAL_SCREENING": 1,
    "EDITOR_ASSIGNED": 3,
    "REVIEWERS_INVITED": 3,
    "IN_REVIEW": 4,
    "DECISION_PENDING": 5,
    "REVISION_SUBMITTED": 5,
    "MINOR_REVISION": 6,
    "MAJOR_REVISION": 6,
    "ACCEPTED": 6,
    "IN_PRODUCTION": 6,
    "PROOFING": 6,
    "SCHEDULED": 6,
    "PUBLISHED": 7,
    "REJECTED": 6,
    "WITHDRAWN": 0,
}
ACCEPTED_STATES = ("ACCEPTED", "IN_PRODUCTION", "PROOFING", "SCHEDULED", "PUBLISHED")
FIRST_DECISION_STATES = ("ACCEPTED", "MINOR_REVISION", "MAJOR_REVISION", "REJECTED")


# ------------------------------------------------------------------ tracker
@router.get("/manuscripts/{id}/tracker")
def tracker(
    ms_id: MsId,
    conn: Conn,
    ctx: Ctx = Depends(require_any("ms.track.own", "queue.view")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    row, view = _load(conn, ctx, policy, ms_id)
    if view == "admin":
        raise Problem(404, "not_found", "Manuscript not found.")
    first = {
        r.to_state: r.at
        for r in conn.execute(
            text(
                "SELECT to_state::text AS to_state, min(at) AS at FROM timeline_events WHERE manuscript_id = :m GROUP BY to_state"
            ),
            {"m": ms_id},
        )
    }
    decided = conn.execute(
        text("SELECT min(decided_at) FROM editorial_decisions WHERE manuscript_id = :m"), {"m": ms_id}
    ).scalar()
    passed = (row.screening or {}).get("passed_at")
    times = [
        row.received_at or first.get("SUBMITTED"),
        datetime.fromisoformat(passed) if passed else None,
        first.get("EDITOR_ASSIGNED"),
        first.get("REVIEWERS_INVITED"),
        first.get("IN_REVIEW"),
        decided,
        first.get("PUBLISHED"),
    ]
    done = DONE.get(row.state_s, 0)
    terminal = row.state_s in policy.terminal_states
    steps = [
        {
            "label": label,
            "status": "done" if i < done else ("current" if i == done and not terminal else "pending"),
            "at": times[i] if i < done else None,
        }
        for i, label in enumerate(STEPS)
    ]
    items = due_items(conn, row, _journal_deadlines(conn, ctx, policy))
    if view == "owner":  # identity firewall: an author is never shown a reviewer's deadline
        items = [i for i in items if not i["key"].startswith(("invite:", "review:"))]
    items.sort(key=lambda i: i["due_at"])
    nxt = (
        {
            "label": items[0]["label"],
            "owner": items[0]["owner"],
            "due_at": items[0]["due_at"],
            "overdue": items[0]["overdue"],
        }
        if items
        else None
    )
    prog = conn.execute(
        text(
            "SELECT reviewers_confirmed, invitations_pending, reports_received FROM v_author_review_progress WHERE manuscript_id = :m"
        ),
        {"m": ms_id},
    ).first()
    in_review_since = first.get("IN_REVIEW")
    days = (
        (datetime.now(UTC) - in_review_since).days
        if in_review_since and row.state_s in ("IN_REVIEW", "DECISION_PENDING")
        else None
    )
    return {
        "tracking_no": row.tracking_no,
        "state": row.state_s,
        "round": row.round,
        "steps": steps,
        "next_action": nxt,
        "review_progress": {
            "reviewers_confirmed": prog.reviewers_confirmed if prog else 0,
            "invitations_pending": prog.invitations_pending if prog else 0,
            "reports_received": prog.reports_received if prog else 0,
            "days_in_review": days,
        },
    }


# ------------------------------------------------------------------ notification inbox (personal; no audit trail by design)
@router.get("/notifications")
def list_notifications(
    conn: Conn,
    ctx: Ctx = Depends(require_session()),
    unread: bool = False,
    limit: int = Query(30, ge=1, le=100),
    before: int | None = Query(None, ge=1),
) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT id, text, link, read_at, at FROM notifications WHERE user_id = :u "
            "AND (NOT :unread OR read_at IS NULL) AND (CAST(:b AS bigint) IS NULL OR id < :b) ORDER BY id DESC LIMIT :l"
        ),
        {"u": ctx.user_id, "unread": unread, "b": before, "l": limit},
    ).all()
    n = conn.execute(
        text("SELECT count(*) FROM notifications WHERE user_id = :u AND read_at IS NULL"), {"u": ctx.user_id}
    ).scalar_one()
    return {
        "unread": n,
        "items": [
            {"id": r.id, "text": r.text, "link": r.link, "read": r.read_at is not None, "at": r.at} for r in rows
        ],
        "next_before": rows[-1].id if len(rows) == limit else None,
    }


@router.post("/notifications/{nid}/read")
def mark_read(nid: int, conn: Conn, ctx: Ctx = Depends(require_session())) -> dict[str, Any]:
    hit = conn.execute(
        text("UPDATE notifications SET read_at = COALESCE(read_at, now()) WHERE id = :i AND user_id = :u RETURNING id"),
        {"i": nid, "u": ctx.user_id},
    ).first()
    if hit is None:  # someone else's notification is indistinguishable from a missing one
        raise Problem(404, "not_found", "Notification not found.")
    conn.commit()
    return {"id": nid, "read": True}


@router.post("/notifications/read-all")
def mark_all_read(conn: Conn, ctx: Ctx = Depends(require_session())) -> dict[str, int]:
    n = conn.execute(
        text("UPDATE notifications SET read_at = now() WHERE user_id = :u AND read_at IS NULL"), {"u": ctx.user_id}
    ).rowcount
    conn.commit()
    return {"marked": n}


# ------------------------------------------------------------------ operational analytics (staff, exact numbers)
def _median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return float(s[mid]) if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


@router.get("/analytics/summary")
def analytics_summary(
    conn: Conn,
    ctx: Ctx = Depends(require_any("analytics", "analytics.own")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    whole = any(policy.can(r, "analytics") for r in ctx.roles)
    scope_sql = "" if whole else " AND m.handling_editor_id = :me"
    p = {"j": ctx.journal.id, "me": ctx.user_id}
    by_state = {
        r.state: r.n
        for r in conn.execute(
            text(
                "SELECT m.state::text AS state, count(*) AS n FROM manuscripts m WHERE m.journal_id = :j AND m.state <> 'DRAFT'"
                + scope_sql
                + " GROUP BY m.state ORDER BY 1"
            ),
            p,
        )
    }
    by_month = [
        {"month": r.month, "submissions": r.n}
        for r in conn.execute(
            text(
                "SELECT to_char(date_trunc('month', m.received_at), 'YYYY-MM') AS month, count(*) AS n FROM manuscripts m "
                "WHERE m.journal_id = :j AND m.received_at IS NOT NULL AND m.received_at >= date_trunc('month', now()) - interval '11 months'"
                + scope_sql
                + " GROUP BY 1 ORDER BY 1"
            ),
            p,
        )
    ]
    accepted = sum(by_state.get(s, 0) for s in ACCEPTED_STATES)
    rejected = by_state.get("REJECTED", 0)
    desk = conn.execute(
        text(
            "SELECT count(DISTINCT d.manuscript_id) FROM editorial_decisions d JOIN manuscripts m ON m.id = d.manuscript_id "
            "WHERE m.journal_id = :j AND d.type::text = 'desk_reject'" + scope_sql
        ),
        p,
    ).scalar_one()
    days = [
        float(r.d)
        for r in conn.execute(
            text(
                "SELECT extract(epoch FROM (min(d.decided_at) - m.received_at)) / 86400 AS d FROM manuscripts m "
                "JOIN editorial_decisions d ON d.manuscript_id = m.id WHERE m.journal_id = :j AND m.received_at IS NOT NULL"
                + scope_sql
                + " GROUP BY m.id, m.received_at"
            ),
            p,
        )
    ]
    stage = [
        {"state": r.state, "avg_days": round(float(r.avg), 2), "n": r.n}
        for r in conn.execute(
            text(
                "SELECT state, avg(days) AS avg, count(*) AS n FROM ("
                "  SELECT t.to_state::text AS state, extract(epoch FROM (lead(t.at) OVER (PARTITION BY t.manuscript_id ORDER BY t.id) - t.at)) / 86400 AS days "
                "  FROM timeline_events t JOIN manuscripts m ON m.id = t.manuscript_id WHERE m.journal_id = :j"
                + scope_sql
                + ") s "
                "WHERE days IS NOT NULL GROUP BY state ORDER BY state"
            ),
            p,
        )
    ]
    rv = conn.execute(
        text(
            "SELECT count(*) FILTER (WHERE a.status IN ('accepted','submitted')) AS accepted, "
            "count(*) FILTER (WHERE a.status = 'declined') AS declined, count(*) FILTER (WHERE a.status = 'expired') AS expired, "
            "avg(extract(epoch FROM (a.submitted_at - a.accepted_at)) / 86400) FILTER (WHERE a.status = 'submitted') AS turnaround "
            "FROM review_assignments a JOIN manuscripts m ON m.id = a.manuscript_id WHERE m.journal_id = :j" + scope_sql
        ),
        p,
    ).one()
    overdue = _overdue(conn, ctx, policy, None if whole else ctx.user_id)
    out: dict[str, Any] = {
        "scope": "journal" if whole else "own",
        "generated_at": datetime.now(UTC),
        "by_state": by_state,
        "submissions_by_month": by_month,
        "outcomes": {
            "accepted": accepted,
            "rejected": rejected,
            "desk_rejected": desk,
            "acceptance_rate": round(accepted / (accepted + rejected), 3) if accepted + rejected else None,
        },
        "median_days_to_first_decision": _median(days),
        "n_first_decision": len(days),
        "stage_average_days": stage,
        "reviewers": {
            "invitations_accepted": rv.accepted,
            "declined": rv.declined,
            "expired": rv.expired,
            "average_turnaround_days": round(float(rv.turnaround), 1) if rv.turnaround is not None else None,
        },
        "overdue": overdue,
    }
    if whole:
        out["editor_workload"] = [
            {"editor": r.name, "active": r.n}
            for r in conn.execute(
                text(
                    "SELECT u.name, count(*) AS n FROM manuscripts m JOIN users u ON u.id = m.handling_editor_id "
                    "WHERE m.journal_id = :j AND m.state::text NOT IN ('PUBLISHED','REJECTED','WITHDRAWN','DRAFT') "
                    "GROUP BY u.id, u.name ORDER BY n DESC, u.name"
                ),
                {"j": ctx.journal.id},
            )
        ]
    return out


def _overdue(conn: Connection, ctx: Ctx, policy: Policy, only_editor: uuid.UUID | None) -> list[dict[str, Any]]:
    base = _journal_deadlines(conn, ctx, policy)
    now = datetime.now(UTC)
    rows = conn.execute(
        text(
            "SELECT id, tracking_no, state::text AS state_s, round, handling_editor_id, submitter_id, screening, received_at, "
            "state_entered_at FROM manuscripts WHERE journal_id = :j AND state::text NOT IN ('DRAFT','PUBLISHED','REJECTED','WITHDRAWN') "
            "AND (CAST(:e AS uuid) IS NULL OR handling_editor_id = :e) ORDER BY id"
        ),
        {"j": ctx.journal.id, "e": only_editor},
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        for it in due_items(conn, row, base, now):
            if it["due_at"] < now:
                out.append(
                    {
                        "tracking_no": row.tracking_no,
                        "item": it["label"],
                        "owner_role": it["owner"],
                        "days_overdue": (now - it["due_at"]).days,
                        "escalated": (now - it["due_at"]).days >= 7,
                    }
                )
    out.sort(key=lambda x: -int(x["days_overdue"]))
    return out


# ------------------------------------------------------------------ public statistics (anyone; small cells suppressed)
@router.get("/public/stats")
def public_stats(response: Response, conn: Conn, journal: Journal = Depends(get_journal)) -> dict[str, Any]:
    j = {"j": journal.id}
    years = {
        str(int(r.y)): r.n
        for r in conn.execute(
            text(
                "SELECT extract(year FROM received_at) AS y, count(*) AS n FROM manuscripts WHERE journal_id = :j "
                "AND received_at IS NOT NULL GROUP BY 1 ORDER BY 1"
            ),
            j,
        )
    }
    total = sum(years.values())
    cells, shown_total = suppress_table(years, total)
    counts = conn.execute(
        text(
            "SELECT count(*) FILTER (WHERE state::text = ANY(:a)) AS accepted, count(*) FILTER (WHERE state = 'REJECTED') AS rejected "
            "FROM manuscripts WHERE journal_id = :j"
        ),
        {"j": journal.id, "a": list(ACCEPTED_STATES)},
    ).one()
    decided = counts.accepted + counts.rejected
    rate = round(counts.accepted / decided, 2) if decided else None
    days = [
        float(r.d)
        for r in conn.execute(
            text(
                "SELECT extract(epoch FROM (min(d.decided_at) - m.received_at)) / 86400 AS d FROM manuscripts m "
                "JOIN editorial_decisions d ON d.manuscript_id = m.id WHERE m.journal_id = :j AND m.received_at IS NOT NULL "
                "GROUP BY m.id, m.received_at"
            ),
            j,
        )
    ]
    median = _median(days)
    published = conn.execute(
        text("SELECT count(*) FROM articles a JOIN issues i ON i.id = a.issue_id WHERE i.journal_id = :j"), j
    ).scalar_one()
    response.headers["Cache-Control"] = "public, max-age=300"
    return {
        "journal": journal.code,
        "minimum_cell_size": K,
        "note": f"Counts below {K} are withheld to protect confidentiality; a rate or median is shown only when every count behind it is at least {K}.",
        "submissions": {
            "total": shown_total,
            "by_year": [{"year": int(c.label), "count": c.count, "suppressed": c.suppressed} for c in cells],
        },
        "acceptance_rate": derived(rate, counts.accepted, counts.rejected),
        "median_days_to_first_decision": derived(None if median is None else round(median, 1), len(days)),
        "published_articles": published if published >= K else None,
    }


# ------------------------------------------------------------------ worker health (EiC, administrator)
@router.get("/admin/jobs")
def jobs(conn: Conn, ctx: Ctx = Depends(require("settings"))) -> dict[str, Any]:
    beat = conn.execute(text("SELECT finished_at FROM job_runs WHERE job = 'heartbeat'")).scalar()
    age = (datetime.now(UTC) - beat).total_seconds() if beat else None
    queue = {
        r.status: r.n
        for r in conn.execute(text("SELECT status::text AS status, count(*) AS n FROM email_outbox GROUP BY 1"))
    }
    runs = [
        {"job": r.job, "started_at": r.started_at, "ok": r.ok, "result": r.result, "error": r.error}
        for r in conn.execute(
            text(
                "SELECT job, started_at, ok, result, error FROM job_runs WHERE job <> 'heartbeat' ORDER BY id DESC LIMIT 50"
            )
        )
    ]
    return {
        "worker": {"last_heartbeat": beat, "alive": age is not None and age < 300},
        "mail": {k: queue.get(k, 0) for k in ("queued", "sent", "failed", "bounced")},
        "recent_runs": runs,
    }
