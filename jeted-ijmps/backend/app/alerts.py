"""Automated alerts for the Editor-in-Chief.

Alerts are worked out from the Indexing page's own data (tracker status, application deadlines, the monitored measures) and the
state of the Crossref deposits. Nothing is fetched from any index or outside service. The rule list and each rule's severity come
from ``policy.json`` (``alert_rules``, generated from the prototype), so the live worker and the prototype agree.

A new alert is sent once, as one message to the Editor-in-Chief (an in-app notification and an e-mail). The keys already sent are
kept in the journal settings (``alerts.notified``); an alert that clears is dropped from that list, so a return is new again.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Connection, text

from app import audit, indexing, publication
from app.config import Settings
from app.mailer import queue_email
from app.policy import Policy
from app.workflow import notify_user

ORDER = {"high": 0, "medium": 1, "info": 2}
SOON_DAYS = 14
READY_FROM = ("not_configured", "configured", "awaiting_eligibility")


def _docs(n: int) -> str:
    return f"{n} {'document' if n == 1 else 'documents'}"


def open_overdue_tasks(conn: Connection, journal_id: Any, today: date) -> list[dict[str, Any]]:
    """Open tasks whose due date has passed, with the assignee's name (read-only)."""
    rows = conn.execute(
        text(
            "SELECT t.id::text AS id, t.title, t.due_on, t.assignee_id::text AS assignee_id, u.name AS assignee_name "
            "FROM tasks t JOIN users u ON u.id = t.assignee_id "
            "WHERE t.journal_id = :j AND t.status = 'open' AND t.due_on IS NOT NULL AND t.due_on < :today "
            "ORDER BY t.due_on, t.id"
        ),
        {"j": journal_id, "today": today},
    ).all()
    return [
        {
            "id": r.id,
            "title": r.title,
            "due_on": r.due_on.isoformat(),
            "assignee_id": r.assignee_id,
            "assignee": r.assignee_name,
        }
        for r in rows
    ]


def evaluate(
    rep: dict[str, Any], policy: Policy, today: date, tasks: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The open alerts for an indexing report and the overdue tasks, most serious first."""
    sev = {r["rule"]: r["severity"] for r in policy.raw["alert_rules"]}  # type: ignore[attr-defined]
    out: list[dict[str, Any]] = []

    def add(rule: str, subject: str | None, title: str, detail: str, owner: str = "") -> None:
        out.append(
            {
                "key": f"{rule}:{subject}" if subject else rule,
                "rule": rule,
                "severity": sev[rule],
                "title": title,
                "detail": detail,
                "subject": subject,
                "owner": owner,
            }
        )

    for t in tasks or []:
        add(
            "task_overdue",
            t["id"],
            f"Task overdue: {t['title']}",
            f"Due {t['due_on']}, assigned to {t['assignee']}.",
            t["assignee"],
        )
        out[-1]["assignee_id"] = t["assignee_id"]

    for x in rep["indexes"]:
        if x["overdue"]:
            add(
                "deadline_overdue",
                x["id"],
                f"{x['name']}: application deadline has passed",
                f"Deadline {x['deadline']}, with {_docs(x['outstanding'])} still outstanding.",
                x["owner"],
            )
        elif x["deadline"] and x["outstanding"] > 0 and x["deadline"] >= today.isoformat():
            days = (date.fromisoformat(x["deadline"]) - today).days
            if days <= SOON_DAYS:
                when = "today" if days == 0 else f"in {days} {'day' if days == 1 else 'days'}"
                add(
                    "deadline_soon",
                    x["id"],
                    f"{x['name']}: application deadline is near",
                    f"Deadline {x['deadline']}, {when}, with {_docs(x['outstanding'])} still outstanding.",
                    x["owner"],
                )
        if x["status"] == "action_required":
            add(
                "action_required",
                x["id"],
                f"{x['name']}: action required",
                f"Next action: {x['action'] or 'none recorded'}. Owner: {x['owner'] or 'none recorded'}.",
                x["owner"],
            )
            if not x["owner"]:
                add(
                    "no_owner",
                    x["id"],
                    f"{x['name']}: nobody is assigned to the action",
                    'The service is marked "Action required" but no owner is recorded.',
                )
        if x["verdict"] == "ready" and x["status"] in READY_FROM:
            add(
                "ready_to_apply",
                x["id"],
                f"{x['name']}: every checked requirement is met",
                "Confirm against the service's own page before applying. This is not a promise of acceptance.",
                x["owner"],
            )
    failed = int(rep["facts"].get("doi_deposits_failed") or 0)
    if failed:
        add(
            "crossref_failed",
            None,
            "Crossref deposits have failed",
            f"{failed} {'article has' if failed == 1 else 'articles have'} a failed DOI deposit.",
        )
    for m in rep["monitor"]:
        if m["status"] == "gap":
            add("monitor_gap", m["key"], f"{m['label']} is below target", f"{m['value']}. {m['detail']}")
    out.sort(key=lambda a: (ORDER[a["severity"]], a["key"]))
    return out


def current(
    conn: Connection, settings: Settings, policy: Policy, journal: Any, now: datetime | None = None
) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    return evaluate(
        indexing.report(conn, settings, policy, journal, now),
        policy,
        now.date(),
        open_overdue_tasks(conn, journal.id, now.date()),
    )


def counts(alerts: list[dict[str, Any]]) -> dict[str, int]:
    return {k: sum(1 for a in alerts if a["severity"] == k) for k in ORDER}


def notify(
    conn: Connection, settings: Settings, policy: Policy, journal: Any, eic: list[Any], now: datetime
) -> dict[str, int]:
    """Send what is new since the last run to the Editor-in-Chief and remember what is open. Returns counts (all zero when idle)."""
    if not publication.automation(journal, policy).get("alerts", True) or not eic:
        return {"alerts": 0, "recipients": 0}
    alerts = current(conn, settings, policy, journal, now)
    seen = set(((journal.settings or {}).get("alerts") or {}).get("notified") or [])
    fresh = [a for a in alerts if a["key"] not in seen]
    keys = sorted(a["key"] for a in alerts)
    if keys != sorted(seen):
        conn.execute(
            text(
                "UPDATE journals SET settings = jsonb_set(COALESCE(settings, '{}'::jsonb), '{alerts}', "
                "CAST(:v AS jsonb), true) WHERE id = :j"
            ),
            {"v": json.dumps({"notified": keys}), "j": journal.id},
        )
    if not fresh:
        conn.commit()
        return {"alerts": 0, "recipients": 0}
    high = sum(1 for a in fresh if a["severity"] == "high")
    subject = f"{journal.code} alerts: {len(fresh)} new" + (f" ({high} high)" if high else "")
    body = (
        "\n".join(f"[{a['severity'].upper()}] {a['title']}: {a['detail']}" for a in fresh)
        + "\n\nOpen the Alerts page in the journal system to see them all."
    )
    users = conn.execute(
        text("SELECT id, email::text AS email FROM users WHERE id = ANY(:ids) AND status = 'active'"), {"ids": eic}
    ).all()
    for u in users:
        notify_user(conn, u.id, subject)
        queue_email(conn, to_address=u.email, to_user_id=u.id, template="alert", subject=subject, body=body)
    due = {a["assignee_id"] for a in fresh if a["rule"] == "task_overdue"}
    for a in fresh:
        if a["rule"] != "task_overdue":
            continue
        who = conn.execute(
            text("SELECT id, email::text AS email FROM users WHERE id = CAST(:i AS uuid) AND status = 'active'"),
            {"i": a["assignee_id"]},
        ).first()
        if who is not None:
            notify_user(conn, who.id, a["title"], "/tasks")
            queue_email(
                conn,
                to_address=who.email,
                to_user_id=who.id,
                template="task",
                subject=a["title"],
                body=f"{a['detail']}\nThis task is past its due date.\n\nOpen the Tasks page in the journal system.",
            )
    audit.record(
        conn,
        action="alerts.notified",
        entity=f"journal:{journal.id}",
        actor_id=None,
        actor_role="system",
        journal_id=journal.id,
        detail={"new": [a["key"] for a in fresh], "recipients": len(users), "assignees": len(due)},
    )
    conn.commit()
    return {"alerts": len(fresh), "recipients": len(users)}
