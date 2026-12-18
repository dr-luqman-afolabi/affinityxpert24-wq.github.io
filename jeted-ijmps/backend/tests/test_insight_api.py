"""B5: tracker, notification inbox, analytics, public statistics, worker health — over HTTP. Needs PostgreSQL 16."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import psycopg
from sqlalchemy import Engine

from app.config import Settings
from app.policy import get_policy
from app.worker import Worker
from tests.helpers import make_account
from tests.reviewhelpers import (  # noqa: F401  (fixtures)
    _scanner_up,
    anon,
    app,
    assigned,
    author,
    eic,
    good_report,
    in_review,
    make_reviewer,
    scanner,
    storage,
)
from tests.subhelpers import Actor
from tests.workerhelpers import MemoryTransport, engine  # noqa: F401


# ------------------------------------------------------------------ tracker
def test_tracker_for_the_author_shows_progress_and_counts_but_no_reviewer(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=2)
    (rv1, _), (rv2, _) = revs
    r = author.get(f"/manuscripts/{ms}/tracker")
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["state"] == "IN_REVIEW" and t["tracking_no"].startswith("JETED-")
    assert [s["status"] for s in t["steps"]] == ["done", "done", "done", "done", "current", "pending", "pending"]
    assert [s["label"] for s in t["steps"]][4] == "Peer review"
    assert all(s["at"] for s in t["steps"][:4]) and all(s["at"] is None for s in t["steps"][4:])
    assert t["review_progress"] == {
        "reviewers_confirmed": 2,
        "invitations_pending": 0,
        "reports_received": 0,
        "days_in_review": 0,
    }
    assert (
        t["next_action"] is None or t["next_action"]["owner"] != "reviewer"
    )  # an author is never shown a reviewer's deadline
    blob = json.dumps(t)
    for who in (rv1, rv2):
        name = admin.execute("SELECT name FROM users WHERE id = %s", (who.id,)).fetchone()[0]  # type: ignore[index]
        assert str(who.id) not in blob and who.email not in blob and name not in blob
    # the editor sees the same tracker; with staff rights the next action may be a reviewer's report
    te = editor.get(f"/manuscripts/{ms}/tracker").json()
    assert te["next_action"] is not None and te["next_action"]["owner"] in ("reviewer", "editor")


def test_tracker_follows_a_decision_and_hides_the_manuscript_from_everyone_else(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid = revs[0]
    assert rv.post(f"/reviews/{aid}/report", json=good_report()).status_code in (200, 201)
    t = author.get(f"/manuscripts/{ms}/tracker").json()
    assert t["state"] == "DECISION_PENDING" and [s["status"] for s in t["steps"]][5] == "current"
    assert t["next_action"]["label"] == "Final editorial decision"
    assert t["review_progress"]["reports_received"] == 1
    other = Actor(app, admin, "author")
    assert other.get(f"/manuscripts/{ms}/tracker").status_code == 404  # not yours: not found, not forbidden
    assert (
        rv.get(f"/manuscripts/{ms}/tracker").status_code == 403
    )  # a reviewer has no tracker (and no manuscript access)
    adm = Actor(app, admin, "admin")
    assert adm.get(f"/manuscripts/{ms}/tracker").status_code == 403
    r = editor.post(
        f"/manuscripts/{ms}/decision",
        json={"type": "reject", "letter": "We cannot publish this paper, for the reasons below."},
    )
    assert r.status_code == 200, r.text
    t = author.get(f"/manuscripts/{ms}/tracker").json()
    assert t["state"] == "REJECTED" and "current" not in [s["status"] for s in t["steps"]] and t["steps"][5]["at"]


# ------------------------------------------------------------------ notification inbox
def test_the_inbox_is_private_pageable_and_markable(app: object, admin: psycopg.Connection) -> None:
    me, someone = Actor(app, admin, "author"), Actor(app, admin, "author")
    for i in range(5):
        admin.execute("INSERT INTO notifications (user_id, text) VALUES (%s, %s)", (me.id, f"note {i}"))
    admin.execute("INSERT INTO notifications (user_id, text) VALUES (%s, 'for someone else')", (someone.id,))
    r = me.get("/notifications", params={"limit": 3}).json()
    assert r["unread"] == 5 and [i["text"] for i in r["items"]] == ["note 4", "note 3", "note 2"] and r["next_before"]
    more = me.get("/notifications", params={"limit": 3, "before": r["next_before"]}).json()
    assert [i["text"] for i in more["items"]] == ["note 1", "note 0"] and more["next_before"] is None
    assert "for someone else" not in json.dumps(r) + json.dumps(more)
    assert me.post(f"/notifications/{r['items'][0]['id']}/read").json() == {"id": r["items"][0]["id"], "read": True}
    assert me.get("/notifications", params={"unread": True}).json()["unread"] == 4
    foreign = admin.execute("SELECT id FROM notifications WHERE user_id = %s", (someone.id,)).fetchone()[0]  # type: ignore[index]
    assert me.post(f"/notifications/{foreign}/read").status_code == 404  # someone else's is simply not there
    assert admin.execute("SELECT read_at FROM notifications WHERE id = %s", (foreign,)).fetchone()[0] is None  # type: ignore[index]
    assert me.post("/notifications/read-all").json() == {"marked": 4}
    assert me.get("/notifications", params={"unread": True}).json() == {"unread": 0, "items": [], "next_before": None}
    assert anon(app).get("/api/v1/notifications").status_code == 401


# ------------------------------------------------------------------ analytics (staff)
def test_analytics_are_scoped_to_the_callers_own_manuscripts_for_an_editor(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    ms2 = Actor(app, admin, "author")
    _other_ms, other_editor = assigned(app, admin, ms2, eic)
    mine = editor.get("/analytics/summary").json()
    assert mine["scope"] == "own" and mine["by_state"] == {"EDITOR_ASSIGNED": 1} and "editor_workload" not in mine
    whole = eic.get("/analytics/summary").json()
    assert whole["scope"] == "journal" and whole["by_state"]["EDITOR_ASSIGNED"] >= 2
    assert {
        "editor": admin.execute("SELECT name FROM users WHERE id = %s", (other_editor.id,)).fetchone()[0],
        "active": 1,
    } in whole["editor_workload"]  # type: ignore[index]
    assert Actor(app, admin, "admin").get("/analytics/summary").status_code == 200
    for who in (author, Actor(app, admin, "reviewer"), Actor(app, admin, "office")):
        assert who.get("/analytics/summary").status_code == 403
    # no titles, names or e-mail addresses in an analytics payload
    title = admin.execute("SELECT title FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]  # type: ignore[index]
    text = json.dumps(mine) + json.dumps(whole)
    assert (not title or title not in text) and author.email not in text


def test_analytics_list_overdue_items_without_identities(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid = revs[0]
    assert rv.post(f"/reviews/{aid}/report", json=good_report()).status_code in (200, 201)  # -> DECISION_PENDING
    admin.execute("UPDATE manuscripts SET state_entered_at = now() - interval '20 days' WHERE id = %s", (ms,))
    data = editor.get("/analytics/summary").json()
    late = [o for o in data["overdue"] if o["item"] == "Final editorial decision"]
    assert (
        len(late) == 1
        and late[0]["days_overdue"] >= 12
        and late[0]["escalated"] is True
        and late[0]["owner_role"] == "editor"
    )
    assert str(rv.id) not in json.dumps(data) and rv.email not in json.dumps(data)
    assert data["reviewers"]["invitations_accepted"] == 1 and data["reviewers"]["average_turnaround_days"] is not None


# ------------------------------------------------------------------ public statistics
def _journal(admin: psycopg.Connection, code: str) -> uuid.UUID:
    return admin.execute(
        "INSERT INTO journals (code, name) VALUES (%s, %s) RETURNING id", (code, f"{code} journal")
    ).fetchone()[0]  # type: ignore[index]


def _ms(
    admin: psycopg.Connection, j: uuid.UUID, submitter: uuid.UUID, year: int, state: str = "IN_REVIEW"
) -> uuid.UUID:
    return admin.execute(
        "INSERT INTO manuscripts (journal_id, submitter_id, state, tracking_no, received_at, title) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
        (j, submitter, state, f"T-{uuid.uuid4().hex[:10]}", datetime(year, 6, 1, tzinfo=UTC), "SECRET-TITLE-CANARY"),
    ).fetchone()[0]  # type: ignore[index]


def _decide(admin: psycopg.Connection, ms: uuid.UUID, by: uuid.UUID, days: int) -> None:
    admin.execute(
        "INSERT INTO editorial_decisions (manuscript_id, round, type, letter, decided_by, decided_at) "
        "SELECT id, 1, 'accept', 'Accepted: the paper meets our standards for publication.', %s, received_at + make_interval(days => %s) FROM manuscripts WHERE id = %s",
        (by, days, ms),
    )


def test_public_statistics_suppress_small_cells_and_never_leak_a_difference(
    app: object, admin: psycopg.Connection
) -> None:
    code = "ST" + uuid.uuid4().hex[:4].upper().translate(str.maketrans("0123456789", "ABCDEFGHIJ"))
    j = _journal(admin, code)
    sub = make_account(admin, "author")["id"]
    hdr = {"x-journal": code}
    c = anon(app)
    get = lambda: c.get("/api/v1/public/stats", headers=hdr)

    empty = get()
    assert empty.status_code == 200 and empty.json()["submissions"] == {"total": None, "by_year": []}

    # 2024: 7, 2025: 3 (small), 2026: 9  -> total 19; 2025 hidden, so 2024 must be hidden too (19 - 9 - 7 would give 2025 away)
    for year, n in ((2024, 7), (2025, 3), (2026, 9)):
        for _ in range(n):
            _ms(admin, j, sub, year)
    body = get().json()
    assert body["minimum_cell_size"] == 5
    assert body["submissions"]["total"] == 19
    assert body["submissions"]["by_year"] == [
        {"year": 2024, "count": None, "suppressed": True},
        {"year": 2025, "count": None, "suppressed": True},
        {"year": 2026, "count": 9, "suppressed": False},
    ]
    assert (
        body["acceptance_rate"] is None
        and body["median_days_to_first_decision"] is None
        and body["published_articles"] is None
    )

    # outcomes: 6 accepted, 4 rejected -> the rejected cell is small, so the RATE is withheld (it would reveal 4)
    accepted = [_ms(admin, j, sub, 2026, "ACCEPTED") for _ in range(6)]
    for _ in range(4):
        _ms(admin, j, sub, 2026, "REJECTED")
    assert get().json()["acceptance_rate"] is None
    _ms(admin, j, sub, 2026, "REJECTED")  # 5 rejected: every count behind the rate is now at least 5
    assert get().json()["acceptance_rate"] == round(6 / 11, 2)

    # median time to first decision needs at least 5 decided manuscripts
    editor = make_account(admin, "editor")["id"]
    for ms, days in zip(accepted[:4], (10, 20, 30, 40), strict=True):
        _decide(admin, ms, editor, days)
    assert get().json()["median_days_to_first_decision"] is None
    _decide(admin, accepted[4], editor, 50)
    assert get().json()["median_days_to_first_decision"] == 30.0

    # an aggregate, nothing else: no title, no id, no person; and a short public cache (no session, no cookies)
    r = get()
    assert "SECRET-TITLE-CANARY" not in r.text and str(sub) not in r.text and not r.headers.get("set-cookie")
    assert r.headers["cache-control"] == "public, max-age=300"
    # another journal's numbers are never mixed in
    assert c.get("/api/v1/public/stats", headers={"x-journal": "JETED"}).json()["submissions"]["total"] != 19
    assert c.get("/api/v1/public/stats", headers={"x-journal": "NOPE"}).status_code == 404


# ------------------------------------------------------------------ worker health
def test_worker_health_is_visible_to_the_eic_and_admin_only(
    app: object, admin: psycopg.Connection, eic: Actor, engine: Engine, app_url: str, scanner, storage
) -> None:
    admin.execute("DELETE FROM job_runs")
    assert eic.get("/admin/jobs").json()["worker"] == {"last_heartbeat": None, "alive": False}
    Worker(
        engine,
        Settings(env="test", database_url=app_url, cookie_secure=False),
        get_policy(),
        MemoryTransport(),
        storage,
        scanner,
    ).tick(force=True)
    data = eic.get("/admin/jobs").json()
    assert data["worker"]["alive"] is True and set(data["mail"]) == {"queued", "sent", "failed", "bounced"}
    assert Actor(app, admin, "admin").get("/admin/jobs").status_code == 200
    for role in ("author", "editor", "reviewer", "office"):
        assert Actor(app, admin, role).get("/admin/jobs").status_code == 403
    admin.execute("UPDATE job_runs SET finished_at = now() - interval '10 minutes' WHERE job = 'heartbeat'")
    assert eic.get("/admin/jobs").json()["worker"]["alive"] is False  # a silent worker is visible
