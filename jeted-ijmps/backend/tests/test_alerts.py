"""Automated alerts: the rules, the API, and the worker that tells the Editor-in-Chief once. Needs PostgreSQL 16."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from sqlalchemy import Engine

from app import alerts
from app.config import Settings
from app.policy import get_policy
from app.worker import Worker, run_alerts
from tests.prodhelpers import GOOD_PUB, new_issue, published_article, reset_publication
from tests.reviewhelpers import anon, app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor
from tests.workerhelpers import MemoryTransport, engine, mail_settings  # noqa: F401

POLICY = get_policy()
TODAY = date(2026, 12, 16)


def ix(id_: str, **o: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "name": id_.upper(),
        "status": "not_configured",
        "verdict": "gaps",
        "deadline": "",
        "overdue": False,
        "outstanding": 0,
        "action": "",
        "owner": "",
        **o,
    }


def plus(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


TASKS = [{"id": "t1", "title": "Send the DOAJ form", "due_on": plus(-2), "assignee_id": "u1", "assignee": "Ada Okoro"}]


def crafted(failed: int = 0) -> dict[str, Any]:
    return {
        "facts": {"doi_deposits_failed": failed},
        "monitor": [
            {
                "key": "metadata",
                "label": "Metadata completeness",
                "value": "60%",
                "status": "gap",
                "detail": "Abstract.",
            },
            {"key": "doi", "label": "DOI registration success", "value": "90%", "status": "watch", "detail": ""},
            {"key": "intl", "label": "International authors", "value": "none", "status": "unknown", "detail": ""},
        ],
        "indexes": [
            ix("a", deadline=plus(-3), overdue=True, outstanding=2, owner="Ada"),
            ix("b", deadline=plus(10), outstanding=1),
            ix("c", deadline=plus(15), outstanding=1),
            ix("d", deadline=plus(0), outstanding=3),
            ix("e", deadline=plus(5), outstanding=0),
            ix("f", status="action_required", action="Send the form", owner="Ada"),
            ix("g", status="action_required"),
            ix("h", verdict="ready"),
            ix("i", verdict="ready", status="under_review"),
            ix("j", verdict="ready", status="confirmed"),
            ix("k", verdict="ready", status="configured"),
        ],
    }


# ------------------------------------------------------------------ the rules
def test_each_rule_fires_on_its_own_condition_and_most_serious_comes_first() -> None:
    got = alerts.evaluate(crafted(failed=2), POLICY, TODAY, TASKS)
    assert [f"{a['key']}:{a['severity']}" for a in got] == [
        "action_required:f:high",
        "action_required:g:high",
        "crossref_failed:high",
        "deadline_overdue:a:high",
        "deadline_soon:b:medium",
        "deadline_soon:d:medium",
        "monitor_gap:metadata:medium",
        "no_owner:g:medium",
        "task_overdue:t1:medium",
        "ready_to_apply:h:info",
        "ready_to_apply:k:info",
    ]


def test_the_policy_lists_exactly_the_rules_the_code_can_fire() -> None:
    fired = {a["rule"] for a in alerts.evaluate(crafted(failed=1), POLICY, TODAY, TASKS)}
    listed = {r["rule"] for r in POLICY.raw["alert_rules"]}  # type: ignore[attr-defined]
    assert fired == listed and len(listed) == 8
    assert {r["severity"] for r in POLICY.raw["alert_rules"]} == {"high", "medium", "info"}  # type: ignore[attr-defined]


def test_the_wording_is_the_same_as_the_prototype() -> None:
    by = {a["key"]: a["detail"] for a in alerts.evaluate(crafted(failed=1), POLICY, TODAY, TASKS)}
    assert by["deadline_overdue:a"] == f"Deadline {plus(-3)}, with 2 documents still outstanding."
    assert by["deadline_soon:b"] == f"Deadline {plus(10)}, in 10 days, with 1 document still outstanding."
    assert by["deadline_soon:d"] == f"Deadline {plus(0)}, today, with 3 documents still outstanding."
    assert by["action_required:f"] == "Next action: Send the form. Owner: Ada."
    assert by["action_required:g"] == "Next action: none recorded. Owner: none recorded."
    assert by["no_owner:g"] == 'The service is marked "Action required" but no owner is recorded.'
    assert by["monitor_gap:metadata"] == "60%. Abstract."
    assert by["crossref_failed"] == "1 article has a failed DOI deposit."
    assert by["task_overdue:t1"] == f"Due {plus(-2)}, assigned to Ada Okoro."
    assert alerts.evaluate({**crafted(failed=3)}, POLICY, TODAY)[2]["detail"] == "3 articles have a failed DOI deposit."


def test_the_edges_of_the_two_week_window_and_of_documents_outstanding() -> None:
    rep = {
        "facts": {},
        "monitor": [],
        "indexes": [
            ix("x", deadline=plus(14), outstanding=1),
            ix("y", deadline=plus(15), outstanding=1),
            ix("z", deadline=plus(1), outstanding=1),
            ix("w", deadline=plus(3), outstanding=0),
            ix("v", deadline=plus(-1), overdue=False, outstanding=1),
        ],
    }
    assert [a["key"] for a in alerts.evaluate(rep, POLICY, TODAY)] == ["deadline_soon:x", "deadline_soon:z"]
    assert alerts.evaluate(rep, POLICY, TODAY)[1]["detail"].endswith("in 1 day, with 1 document still outstanding.")


def test_a_service_that_is_already_applied_for_is_not_called_ready() -> None:
    rep = {
        "facts": {},
        "monitor": [],
        "indexes": [
            ix(s, verdict="ready", status=s)
            for s in ("application_submitted", "under_review", "confirmed", "action_required")
        ]
        + [ix("p", verdict="gaps", status="configured"), ix("q", verdict="confirm", status="configured")],
    }
    assert [a["rule"] for a in alerts.evaluate(rep, POLICY, TODAY)] == ["action_required", "no_owner"]


# ------------------------------------------------------------------ the API
@pytest.fixture()
def clean(admin: psycopg.Connection) -> None:
    reset_publication(admin)
    admin.execute(
        "UPDATE journals SET settings = %s WHERE code = 'JETED'", (Jsonb({"automation": {"autoDecide": False}}),)
    )


def keys(eic: Actor) -> set[str]:
    r = eic.get("/admin/alerts")
    assert r.status_code == 200, r.text
    return {a["key"] for a in r.json()["alerts"]}


def test_only_the_editor_in_chief_and_admins_read_alerts(app, admin, clean) -> None:
    for role in ("author", "reviewer", "editor", "production", "office", "integrity"):
        assert Actor(app, admin, role).get("/admin/alerts").status_code == 403, role
    assert Actor(app, admin, "admin").get("/admin/alerts").status_code == 200
    assert anon(app).get("/api/v1/admin/alerts").status_code == 401


def test_alerts_follow_what_the_indexing_page_records(app, admin, eic, clean) -> None:
    assert "monitor_gap:board" in keys(eic)  # no board recorded: not drawn from several institutions
    board = [{"name": f"Prof {c}", "affiliation": f"University {c}", "country": c} for c in "ABC"]
    assert eic.put("/admin/indexing", json={"board": board}).status_code == 200
    assert "monitor_gap:board" not in keys(eic)

    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    body = {
        "tracker": {
            "doaj": {"status": "action_required", "action": "Send the form", "owner": "", "deadline": yesterday}
        }
    }
    assert eic.put("/admin/indexing", json=body).status_code == 200
    got = {a["key"]: a for a in eic.get("/admin/alerts").json()["alerts"]}
    assert {"action_required:doaj", "no_owner:doaj", "deadline_overdue:doaj"} <= set(got)
    assert got["action_required:doaj"]["detail"] == "Next action: Send the form. Owner: none recorded."
    assert got["deadline_overdue:doaj"]["detail"] == f"Deadline {yesterday}, with 3 documents still outstanding."
    counts = eic.get("/admin/alerts").json()["counts"]
    assert counts["high"] >= 2 and counts["medium"] >= 1 and sum(counts.values()) == len(got)

    eic.put(
        "/admin/indexing", json={"tracker": {"doaj": {"owner": "Ada Okoro", "docs": {"0": True, "1": True, "2": True}}}}
    )
    after = keys(eic)
    assert "no_owner:doaj" not in after and "deadline_overdue:doaj" not in after  # owner named, every document done
    assert "action_required:doaj" in after  # still waiting on the action itself


def test_failed_crossref_deposits_raise_a_high_alert(app, admin, author, eic, clean) -> None:
    reset_publication(admin, publication={**GOOD_PUB})
    new_issue(eic, 8, 1, 2027)
    _, art = published_article(app, admin, author, eic)
    assert "crossref_failed" not in keys(eic)
    admin.execute("UPDATE doi_deposits SET status = 'failed' WHERE article_id = %s", (art,))
    got = {a["key"]: a for a in eic.get("/admin/alerts").json()["alerts"]}
    assert (
        got["crossref_failed"]["severity"] == "high"
        and got["crossref_failed"]["detail"] == "1 article has a failed DOI deposit."
    )


# ------------------------------------------------------------------ the worker
def sent(admin: psycopg.Connection) -> list[tuple[str, str, str]]:
    return [
        (r[0], r[1], r[2])
        for r in admin.execute(
            "SELECT to_address, subject, body FROM email_outbox WHERE template = 'alert' ORDER BY id"
        )
    ]


def eic_count(admin: psycopg.Connection) -> int:
    return int(
        admin.execute(
            "SELECT count(DISTINCT jr.user_id) FROM journal_roles jr JOIN users u ON u.id = jr.user_id "
            "WHERE jr.role = 'eic' AND u.status = 'active'"
        ).fetchone()[0]  # type: ignore[index]
    )


def test_a_new_alert_is_sent_once_to_every_editor_in_chief(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    eic.put(
        "/admin/indexing",
        json={"tracker": {"doaj": {"status": "action_required", "action": "Send the form", "owner": "Ada"}}},
    )
    before, n_eic = len(sent(admin)), eic_count(admin)
    notes = admin.execute("SELECT count(*) FROM notifications").fetchone()[0]  # type: ignore[index]
    first = run_alerts(engine, mail_settings, POLICY)
    assert first["recipients"] == n_eic and first["alerts"] >= 2 and first["errors"] == 0
    rows = sent(admin)[before:]
    assert len(rows) == n_eic
    subject, body = rows[0][1], rows[0][2]
    assert subject.startswith("JETED alerts: ") and "new" in subject and "(1 high)" in subject
    assert "[HIGH] DOAJ: action required: Next action: Send the form. Owner: Ada." in body
    assert "Open the Alerts page" in body
    assert admin.execute("SELECT count(*) FROM notifications").fetchone()[0] - notes == n_eic  # type: ignore[index]
    again = run_alerts(engine, mail_settings, POLICY)
    assert again == {"alerts": 0, "recipients": 0, "errors": 0} and len(sent(admin)) == before + n_eic


def test_an_alert_that_clears_and_returns_is_sent_again(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    eic.put(
        "/admin/indexing", json={"tracker": {"doaj": {"status": "action_required", "action": "Do it", "owner": "Ada"}}}
    )
    run_alerts(engine, mail_settings, POLICY)
    n = len(sent(admin))
    eic.put("/admin/indexing", json={"tracker": {"doaj": {"status": "configured"}}})
    assert run_alerts(engine, mail_settings, POLICY)["alerts"] == 0 and len(sent(admin)) == n  # clearing sends nothing
    notified = admin.execute("SELECT settings->'alerts'->'notified' FROM journals WHERE code = 'JETED'").fetchone()[0]  # type: ignore[index]
    assert "action_required:doaj" not in notified
    eic.put("/admin/indexing", json={"tracker": {"doaj": {"status": "action_required"}}})
    got = run_alerts(engine, mail_settings, POLICY)
    assert got["alerts"] == 1 and len(sent(admin)) > n  # the action alert, and only it
    assert "JETED alerts: 1 new (1 high)" == sent(admin)[-1][1]


def test_with_the_switch_off_nothing_is_sent_but_the_list_stays(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    admin.execute(
        "UPDATE journals SET settings = %s WHERE code = 'JETED'",
        (Jsonb({"automation": {"autoDecide": False, "alerts": False}}),),
    )
    eic.put("/admin/indexing", json={"tracker": {"doaj": {"status": "action_required", "owner": "Ada"}}})
    n = len(sent(admin))
    assert run_alerts(engine, mail_settings, POLICY) == {"alerts": 0, "recipients": 0, "errors": 0}
    assert len(sent(admin)) == n and "action_required:doaj" in keys(eic)
    admin.execute(
        "UPDATE journals SET settings = jsonb_set(settings, '{automation,alerts}', 'true') WHERE code = 'JETED'"
    )
    assert run_alerts(engine, mail_settings, POLICY)["alerts"] >= 1  # switched back on: what is open is now sent


def test_an_idle_pass_leaves_no_row_in_the_job_ledger_and_a_busy_one_does(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    w = Worker(engine, mail_settings, POLICY, MemoryTransport(), None, None)  # type: ignore[arg-type]
    assert w.SCHEDULE["alerts"] == 900
    eic.put("/admin/indexing", json={"tracker": {"doaj": {"status": "action_required", "owner": "Ada"}}})
    admin.execute("DELETE FROM job_runs WHERE job = 'alerts'")
    w.run_job("alerts")
    assert admin.execute("SELECT count(*) FROM job_runs WHERE job = 'alerts' AND ok").fetchone()[0] == 1  # type: ignore[index]
    w.run_job("alerts")
    assert admin.execute("SELECT count(*) FROM job_runs WHERE job = 'alerts'").fetchone()[0] == 1  # type: ignore[index]


def test_the_audit_log_records_who_was_told_but_not_what_it_said(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    eic.put(
        "/admin/indexing",
        json={"tracker": {"doaj": {"status": "action_required", "action": "Secret plan", "owner": "Ada Okoro"}}},
    )
    run_alerts(engine, mail_settings, POLICY)
    row = admin.execute(
        "SELECT actor_role, detail FROM audit_events WHERE action = 'alerts.notified' ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row is not None and row[0] == "system"
    assert (
        "action_required:doaj" in row[1]["new"] and "Secret plan" not in str(row[1]) and "Ada Okoro" not in str(row[1])
    )
