"""Assigned tasks: who may do what, the checks, the notices, closing for good, isolation, and the overdue alert. Needs PostgreSQL 16."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from sqlalchemy import Engine

from app import alerts
from app.config import Settings
from app.policy import get_policy
from app.worker import run_alerts
from tests.helpers import journal_id, make_account
from tests.reviewhelpers import anon, app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor
from tests.workerhelpers import MemoryTransport, engine, mail_settings  # noqa: F401

POLICY = get_policy()
STAFF = ("editor", "eic", "admin", "office", "production", "integrity")


def day(n: int) -> str:
    return (datetime.now(UTC) + timedelta(days=n)).date().isoformat()


@pytest.fixture()
def clean(admin: psycopg.Connection) -> None:
    admin.execute("SET session_replication_role = replica")
    admin.execute("DELETE FROM tasks")
    admin.execute("SET session_replication_role = DEFAULT")
    admin.execute(
        "UPDATE journals SET settings = %s WHERE code = 'JETED'", (Jsonb({"automation": {"autoDecide": False}}),)
    )


def make(eic: Actor, who: Actor, **o: Any) -> dict[str, Any]:
    r = eic.post("/admin/tasks", json={"title": "Send the DOAJ form", "assignee_id": str(who.id), **o})
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def mails(admin: psycopg.Connection, user: uuid.UUID) -> list[tuple[str, str]]:
    return [
        (r[0], r[1])
        for r in admin.execute(
            "SELECT subject, body FROM email_outbox WHERE template = 'task' AND to_user_id = %s ORDER BY id", (user,)
        )
    ]


# ------------------------------------------------------------------ who may do what
def test_only_the_editor_in_chief_and_admins_manage_tasks(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    for role in ("author", "reviewer", "editor", "production", "office", "integrity"):
        a = Actor(app, admin, role)
        assert a.post("/admin/tasks", json={"title": "Do it", "assignee_id": str(who.id)}).status_code == 403, role
        assert a.get("/admin/tasks").status_code == 403, role
    t = make(eic, who)
    ed = Actor(app, admin, "editor")
    assert ed.patch(f"/admin/tasks/{t['id']}", json={"title": "Other"}).status_code == 403
    assert ed.post(f"/admin/tasks/{t['id']}/cancel", json={"reason": "Not needed"}).status_code == 403
    assert Actor(app, admin, "admin").get("/admin/tasks").status_code == 200
    assert anon(app).get("/api/v1/admin/tasks").status_code == 401


def test_staff_see_their_own_tasks_and_authors_and_reviewers_cannot(app, admin, eic, clean) -> None:
    me, other = Actor(app, admin, "editor"), Actor(app, admin, "editor")
    make(eic, me, title="Mine one")
    make(eic, other, title="Not mine")
    got = me.get("/tasks/mine").json()
    assert [t["title"] for t in got["tasks"]] == ["Mine one"] and got["open"] == 1
    for role in ("author", "reviewer"):
        assert Actor(app, admin, role).get("/tasks/mine").status_code == 403, role
    for role in STAFF:
        assert Actor(app, admin, role).get("/tasks/mine").status_code == 200, role


# ------------------------------------------------------------------ creating
def test_a_task_is_created_with_a_card_a_notice_an_email_and_an_audit_row(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who, detail="Use the 2027 form.", due_on=day(5), subject="doaj")
    assert t["status"] == "open" and t["overdue"] is False and t["due_on"] == day(5) and t["subject"] == "doaj"
    assert t["assignee"]["id"] == str(who.id) and t["created_by"]["id"] == str(eic.id) and t["closing_note"] == ""
    notes = admin.execute("SELECT text FROM notifications WHERE user_id = %s", (who.id,)).fetchall()
    assert [n[0] for n in notes] == ["New task for you: Send the DOAJ form"]
    ((subject, body),) = mails(admin, who.id)
    assert subject == "New task for you: Send the DOAJ form" and "Use the 2027 form." in body and "Due:" in body
    row = admin.execute(
        "SELECT actor_id, detail FROM audit_events WHERE action = 'task.create' AND entity = %s", (f"task:{t['id']}",)
    ).fetchone()
    assert row is not None and row[0] == eic.id and row[1]["assignee"] == str(who.id)
    assert "Use the 2027 form." not in str(row[1]) and "Send the DOAJ" not in str(row[1])  # kinds, never the text


def test_the_checks_on_a_new_task(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "production")
    ok = {"title": "Do the thing", "assignee_id": str(who.id)}

    def code(**o: Any) -> tuple[int, str]:
        r = eic.post("/admin/tasks", json={**ok, **o})
        return r.status_code, (r.json().get("code") or "") if r.status_code != 201 else ""

    assert code(due_on=day(-1)) == (422, "due_in_past")
    assert code(due_on=day(0))[0] == 201  # today is allowed
    assert code(subject="no-such-index") == (422, "unknown_index")
    assert code(title="ab")[0] == 422 and code(title="x" * 201)[0] == 422 and code(title="   ")[0] == 422
    assert code(title="abc")[0] == 201 and code(title="x" * 200)[0] == 201
    assert code(detail="d" * 2001)[0] == 422
    assert eic.post("/admin/tasks", json={**ok, "color": "red"}).status_code == 422  # unknown field refused
    for role in ("author", "reviewer"):  # not staff
        r = eic.post("/admin/tasks", json={**ok, "assignee_id": str(Actor(app, admin, role).id)})
        assert (r.status_code, r.json()["code"]) == (422, "not_assignable"), role
    assert eic.post("/admin/tasks", json={**ok, "assignee_id": str(uuid.uuid4())}).status_code == 422
    suspended = Actor(app, admin, "editor")
    admin.execute("UPDATE users SET status = 'suspended' WHERE id = %s", (suspended.id,))
    assert eic.post("/admin/tasks", json={**ok, "assignee_id": str(suspended.id)}).status_code == 422
    nobody = make_account(admin)  # an account with no role in this journal
    assert eic.post("/admin/tasks", json={**ok, "assignee_id": str(nobody["id"])}).status_code == 422


def test_every_staff_role_can_be_given_a_task(app, admin, eic, clean) -> None:
    for role in STAFF:
        assert make(eic, Actor(app, admin, role))["assignee"]["name"]


# ------------------------------------------------------------------ changing
def test_changing_and_handing_over_an_open_task(app, admin, eic, clean) -> None:
    a, b = Actor(app, admin, "editor"), Actor(app, admin, "office")
    t = make(eic, a, due_on=day(3))
    r = eic.patch(f"/admin/tasks/{t['id']}", json={"title": "Renamed", "due_on": day(9), "subject": "scopus"})
    assert r.status_code == 200 and r.json()["title"] == "Renamed" and r.json()["due_on"] == day(9)
    assert len(mails(admin, a.id)) == 1 and not mails(admin, b.id)  # a title change tells nobody
    r = eic.patch(f"/admin/tasks/{t['id']}", json={"assignee_id": str(b.id)})
    assert r.status_code == 200 and r.json()["assignee"]["id"] == str(b.id)
    assert [s for s, _ in mails(admin, b.id)] == ["Task handed to you: Renamed"]
    assert len(mails(admin, a.id)) == 1
    same = eic.patch(f"/admin/tasks/{t['id']}", json={"assignee_id": str(b.id)})
    assert same.status_code == 200 and len(mails(admin, b.id)) == 1  # the same person is not told again
    assert eic.patch(f"/admin/tasks/{t['id']}", json={"due_on": day(-1)}.copy()).json()["code"] == "due_in_past"
    assert eic.patch(f"/admin/tasks/{t['id']}", json={"due_on": None}).json()["due_on"] is None  # a date can be cleared
    assert eic.patch(f"/admin/tasks/{t['id']}", json={"subject": "nope"}).json()["code"] == "unknown_index"
    assert (
        eic.patch(f"/admin/tasks/{t['id']}", json={"assignee_id": str(Actor(app, admin, "author").id)}).status_code
        == 422
    )
    assert eic.patch(f"/admin/tasks/{uuid.uuid4()}", json={"title": "Zed"}).status_code == 404
    kinds = [
        r[0]["changed"]
        for r in admin.execute(
            "SELECT detail FROM audit_events WHERE action = 'task.update' AND entity = %s ORDER BY seq",
            (f"task:{t['id']}",),
        )
    ]
    assert kinds[0] == ["due_on", "subject", "title"] and "Renamed" not in str(kinds)


# ------------------------------------------------------------------ closing
def test_the_assignee_finishes_a_task_and_the_creator_is_told(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who)
    r = who.post(f"/tasks/{t['id']}/complete", json={"note": "  Form sent on Monday.  "})
    assert r.status_code == 200
    c = r.json()
    assert (
        c["status"] == "done"
        and c["closing_note"] == "Form sent on Monday."
        and c["closed_at"]
        and c["overdue"] is False
    )
    ((subject, body),) = mails(admin, eic.id)
    assert subject == "Task done: Send the DOAJ form" and "Form sent on Monday." in body
    audit_row = admin.execute(
        "SELECT actor_id, detail FROM audit_events WHERE action = 'task.complete' AND entity = %s", (f"task:{t['id']}",)
    ).fetchone()
    assert audit_row[0] == who.id and audit_row[1] == {"by_assignee": True}  # type: ignore[index]
    assert who.post(f"/tasks/{t['id']}/complete", json={}).status_code == 409
    admin.execute("SET session_replication_role = replica")  # the date passes after it was closed
    admin.execute("UPDATE tasks SET due_on = %s WHERE id = %s", (day(-9), t["id"]))
    admin.execute("SET session_replication_role = DEFAULT")
    assert (
        who.get("/tasks/mine", params={"status": "all"}).json()["tasks"][0]["overdue"] is False
    )  # closed is never overdue
    assert (
        who.get("/tasks/mine").json()["open"] == 0
        and len(who.get("/tasks/mine", params={"status": "closed"}).json()["tasks"]) == 1
    )


def test_completing_with_no_body_at_all_is_fine(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "production")
    t = make(eic, who)
    r = who.post(f"/tasks/{t['id']}/complete")
    assert r.status_code == 200 and r.json()["closing_note"] == ""


def test_other_staff_cannot_finish_someone_elses_task_but_a_manager_can(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who)
    for role in ("editor", "office", "production", "integrity"):
        assert Actor(app, admin, role).post(f"/tasks/{t['id']}/complete", json={}).status_code == 403, role
    for role in ("author", "reviewer"):
        assert Actor(app, admin, role).post(f"/tasks/{t['id']}/complete", json={}).status_code == 403, role
    assert (
        Actor(app, admin, "admin").post(f"/tasks/{t['id']}/complete", json={"note": "Done for them"}).status_code == 200
    )
    assert admin.execute(
        "SELECT detail FROM audit_events WHERE action = 'task.complete' AND entity = %s", (f"task:{t['id']}",)
    ).fetchone()[0] == {"by_assignee": False}  # type: ignore[index]
    assert who.post(f"/tasks/{uuid.uuid4()}/complete", json={}).status_code == 404
    assert who.post(f"/tasks/{t['id']}/complete", json={"note": "n" * 1001}).status_code == 422


def test_a_manager_who_made_the_task_is_not_mailed_about_finishing_it(app, admin, eic, clean) -> None:
    t = make(eic, eic)  # given to themselves
    assert eic.post(f"/tasks/{t['id']}/complete", json={}).status_code == 200
    assert mails(admin, eic.id)[0][0].startswith("New task for you") and len(mails(admin, eic.id)) == 1


def test_cancelling_needs_a_reason_and_tells_the_assignee(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who)
    assert eic.post(f"/admin/tasks/{t['id']}/cancel", json={"reason": "ab"}).status_code == 422
    assert eic.post(f"/admin/tasks/{t['id']}/cancel", json={}).status_code == 422
    r = eic.post(f"/admin/tasks/{t['id']}/cancel", json={"reason": "No longer needed"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["closing_note"] == "No longer needed"
    assert [s for s, _ in mails(admin, who.id)][-1] == "Task cancelled: Send the DOAJ form"
    assert eic.post(f"/admin/tasks/{t['id']}/cancel", json={"reason": "Again please"}).status_code == 409
    assert who.post(f"/tasks/{t['id']}/complete", json={}).status_code == 409
    assert eic.patch(f"/admin/tasks/{t['id']}", json={"title": "Changed"}).json()["code"] == "task_closed"
    assert (
        admin.execute(
            "SELECT detail FROM audit_events WHERE action = 'task.cancel' AND entity = %s", (f"task:{t['id']}",)
        ).fetchone()[0]
        == {}
    )  # type: ignore[index]
    assert eic.post(f"/admin/tasks/{uuid.uuid4()}/cancel", json={"reason": "Nothing here"}).status_code == 404


def test_the_database_itself_keeps_closed_tasks_closed_and_tasks_undeletable(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    open_t, done_t = make(eic, who), make(eic, who)
    who.post(f"/tasks/{done_t['id']}/complete", json={})
    for sql in (
        "UPDATE tasks SET title = 'Edited later' WHERE id = %s",
        "UPDATE tasks SET status = 'open', closed_at = NULL, closed_by = NULL WHERE id = %s",
        "UPDATE tasks SET closing_note = 'rewritten' WHERE id = %s",
    ):
        with pytest.raises(psycopg.Error):
            admin.execute(sql, (done_t["id"],))
    for t in (open_t, done_t):
        with pytest.raises(psycopg.Error, match="cannot be deleted"):
            admin.execute("DELETE FROM tasks WHERE id = %s", (t["id"],))
    for sql in (
        "UPDATE tasks SET created_by = assignee_id WHERE id = %s",
        "UPDATE tasks SET created_at = now() - interval '9 days' WHERE id = %s",
        "UPDATE tasks SET journal_id = gen_random_uuid() WHERE id = %s",
        "UPDATE tasks SET status = 'done' WHERE id = %s",  # closing without a closer
        "UPDATE tasks SET title = 'ab' WHERE id = %s",
        "UPDATE tasks SET subject = 'Not Valid!' WHERE id = %s",
    ):
        with pytest.raises(psycopg.Error):
            admin.execute(sql, (open_t["id"],))
    assert admin.execute("SELECT title FROM tasks WHERE id = %s", (open_t["id"],)).fetchone()[0] == "Send the DOAJ form"  # type: ignore[index]


# ------------------------------------------------------------------ lists
def test_the_list_filters_and_counts(app, admin, eic, clean) -> None:
    a, b = Actor(app, admin, "editor"), Actor(app, admin, "office")
    t1, t2, t3 = make(eic, a, due_on=day(9)), make(eic, b, due_on=day(2)), make(eic, a)
    eic.post(f"/admin/tasks/{t3['id']}/cancel", json={"reason": "Not needed"})
    admin.execute("UPDATE tasks SET due_on = %s WHERE id = %s", (day(-2), t1["id"]))
    got = eic.get("/admin/tasks").json()
    assert [t["id"] for t in got["tasks"]] == [t1["id"], t2["id"]]  # soonest due first, closed hidden
    assert got["open"] == 2 and got["overdue"] == 1 and got["tasks"][0]["overdue"] is True
    assert [t["id"] for t in eic.get("/admin/tasks", params={"status": "closed"}).json()["tasks"]] == [t3["id"]]
    assert len(eic.get("/admin/tasks", params={"status": "all"}).json()["tasks"]) == 3
    assert [t["id"] for t in eic.get("/admin/tasks", params={"assignee_id": str(b.id)}).json()["tasks"]] == [t2["id"]]
    assert eic.get("/admin/tasks", params={"status": "bogus"}).status_code == 422


def test_tasks_of_another_journal_are_invisible(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who)
    other = admin.execute("INSERT INTO journals (code, name) VALUES ('OTHR', 'Other') RETURNING id").fetchone()[0]  # type: ignore[index]
    try:
        admin.execute(
            "INSERT INTO tasks (journal_id, title, assignee_id, created_by) VALUES (%s, 'Foreign task', %s, %s)",
            (other, who.id, eic.id),
        )
        assert [x["title"] for x in eic.get("/admin/tasks", params={"status": "all"}).json()["tasks"]] == [t["title"]]
        foreign = admin.execute("SELECT id FROM tasks WHERE title = 'Foreign task'").fetchone()[0]  # type: ignore[index]
        assert eic.patch(f"/admin/tasks/{foreign}", json={"title": "Hijacked"}).status_code == 404
        assert who.post(f"/tasks/{foreign}/complete", json={}).status_code == 404
    finally:
        admin.execute("SET session_replication_role = replica")
        admin.execute("DELETE FROM tasks WHERE journal_id = %s", (other,))
        admin.execute("SET session_replication_role = DEFAULT")
        admin.execute("DELETE FROM journals WHERE id = %s", (other,))
    assert journal_id(admin) != other


# ------------------------------------------------------------------ the overdue alert
def test_an_overdue_open_task_is_an_alert_and_a_done_or_future_one_is_not(app, admin, eic, clean) -> None:
    who = Actor(app, admin, "editor")
    late, soon, done, gone = make(eic, who), make(eic, who, due_on=day(4)), make(eic, who), make(eic, who)
    make(eic, who, due_on=day(0))  # due today is not yet late
    admin.execute(
        "UPDATE tasks SET due_on = %s WHERE id = ANY(%s::uuid[])", (day(-3), [late["id"], done["id"], gone["id"]])
    )
    who.post(f"/tasks/{done['id']}/complete", json={})
    eic.post(f"/admin/tasks/{gone['id']}/cancel", json={"reason": "Not needed"})
    got = {a["key"]: a for a in eic.get("/admin/alerts").json()["alerts"] if a["rule"] == "task_overdue"}
    assert list(got) == [f"task_overdue:{late['id']}"]
    a = got[f"task_overdue:{late['id']}"]
    assert (
        a["severity"] == "medium" and a["title"] == "Task overdue: Send the DOAJ form" and a["owner"] == "Test Person"
    )
    assert a["detail"] == f"Due {day(-3)}, assigned to {a['owner']}." and soon["id"] not in str(got)


def test_the_worker_tells_the_assignee_and_the_editor_in_chief_once(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who)
    admin.execute("UPDATE tasks SET due_on = %s WHERE id = %s", (day(-1), t["id"]))
    before = len(mails(admin, who.id))
    first = run_alerts(engine, mail_settings, POLICY)
    assert first["alerts"] >= 1 and first["errors"] == 0
    sent = mails(admin, who.id)[before:]
    assert [s for s, _ in sent] == ["Task overdue: Send the DOAJ form"] and "past its due date" in sent[0][1]
    assert "Task overdue: Send the DOAJ form" in [
        r[0] for r in admin.execute("SELECT text FROM notifications WHERE user_id = %s", (who.id,))
    ]
    digest = admin.execute(
        "SELECT body FROM email_outbox WHERE template = 'alert' AND to_user_id = %s ORDER BY id DESC LIMIT 1", (eic.id,)
    ).fetchone()
    assert digest is not None and "Task overdue: Send the DOAJ form" in digest[0]
    run_alerts(engine, mail_settings, POLICY)
    assert len(mails(admin, who.id)) == before + 1  # not again
    row = admin.execute(
        "SELECT detail FROM audit_events WHERE action = 'alerts.notified' ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row is not None and row[0]["assignees"] == 1 and "Send the DOAJ" not in str(row[0])


def test_finishing_an_overdue_task_clears_its_alert(
    app, admin, eic, engine: Engine, mail_settings: Settings, clean
) -> None:
    who = Actor(app, admin, "editor")
    t = make(eic, who)
    admin.execute("UPDATE tasks SET due_on = %s WHERE id = %s", (day(-1), t["id"]))
    run_alerts(engine, mail_settings, POLICY)
    who.post(f"/tasks/{t['id']}/complete", json={})
    run_alerts(engine, mail_settings, POLICY)
    notified = admin.execute("SELECT settings->'alerts'->'notified' FROM journals WHERE code = 'JETED'").fetchone()[0]  # type: ignore[index]
    assert f"task_overdue:{t['id']}" not in notified
    assert not [a for a in eic.get("/admin/alerts").json()["alerts"] if a["rule"] == "task_overdue"]


def test_the_alert_module_reads_overdue_tasks_in_order(app, admin, eic, engine: Engine, clean) -> None:
    who = Actor(app, admin, "editor")
    a, b = make(eic, who, title="Second one"), make(eic, who, title="First one")
    admin.execute("UPDATE tasks SET due_on = %s WHERE id = %s", (day(-1), a["id"]))
    admin.execute("UPDATE tasks SET due_on = %s WHERE id = %s", (day(-5), b["id"]))
    with engine.connect() as conn:
        jid = journal_id(admin)
        conn.execute(__import__("sqlalchemy").text("SELECT set_config('app.journal_id', :j, true)"), {"j": str(jid)})
        rows = alerts.open_overdue_tasks(conn, jid, datetime.now(UTC).date())
    assert [r["title"] for r in rows] == ["First one", "Second one"]
