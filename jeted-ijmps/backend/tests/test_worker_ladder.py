"""B5 exit criterion: "the reminder ladder fires exactly once per step across a worker restart (frozen-clock tests)". Needs PostgreSQL 16.

Time is never waited for: every job takes an explicit `now`, so the tests set the clock to the due date plus an offset.
A "restart" is a brand-new engine and a brand-new Worker object: nothing is remembered in memory, only in the database.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy import Engine

from app import worker as worker_mod
from app.config import Settings
from app.db import make_engine
from app.policy import get_policy
from app.worker import Worker, run_expiry, run_reminders, run_rescan
from tests.helpers import make_account
from tests.reviewhelpers import (  # noqa: F401  (fixtures)
    LETTER,
    _scanner_up,
    accept,
    app,
    assigned,
    author,
    eic,
    good_report,
    in_review,
    invite,
    make_reviewer,
    scanner,
    state_of,
    storage,
)
from tests.subhelpers import Actor
from tests.workerhelpers import MemoryTransport, engine, queue_rows  # noqa: F401

POLICY = get_policy()
DAY = timedelta(days=1)


def decision_pending(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> tuple[str, Actor, Actor, str]:
    ms, editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid = revs[0]
    r = rv.post(f"/reviews/{aid}/report", json=good_report())
    assert r.status_code in (200, 201), r.text
    assert state_of(admin, ms) == "DECISION_PENDING"
    return ms, editor, rv, aid


def due_of(admin: psycopg.Connection, ms: str, days: int) -> datetime:
    return admin.execute("SELECT state_entered_at FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0] + days * DAY  # type: ignore[index]


def reminders(admin: psycopg.Connection, user: uuid.UUID, ms: str | None = None) -> list[str]:
    """Reminder subjects for a user; with `ms`, only those about that manuscript (staff mail names the tracking number)."""
    tracking = (
        admin.execute("SELECT tracking_no FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0] if ms else None  # type: ignore[index]
    )
    return [
        r[0]
        for r in admin.execute(
            "SELECT subject FROM email_outbox WHERE to_user_id = %s AND template = 'reminder' "
            "AND (%s::text IS NULL OR body LIKE '%%' || %s || '%%') ORDER BY id",
            (user, tracking, tracking),
        )
    ]


def steps(admin: psycopg.Connection, ms: str) -> dict[str, bool]:
    return dict(
        admin.execute("SELECT ladder_step, delivered FROM reminders_sent WHERE manuscript_id = %s", (ms,)).fetchall()
    )


def test_each_step_fires_exactly_once_even_across_restarts(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine, app_url: str
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    due = due_of(admin, ms, 7)  # decision: 7 days from entering DECISION_PENDING
    plan = [  # (clock, editor's total, EiC's total) AFTER running at that clock
        (due - 3 * DAY - timedelta(minutes=1), 0, 0),
        (due - 3 * DAY, 1, 0),  # T-3  -> handling editor
        (due, 2, 0),  # T    -> handling editor
        (due + 1 * DAY, 3, 0),  # T+1  -> handling editor
        (due + 3 * DAY, 3, 1),  # T+3  -> owner is the editor, so the Editor-in-Chief
        (due + 7 * DAY, 3, 2),  # T+7  -> Editor-in-Chief (escalation)
        (due + 30 * DAY, 3, 2),  # nothing more, ever
    ]
    for n, (clock, want_editor, want_eic) in enumerate(plan):
        for rerun in range(3):
            eng = make_engine(Settings(env="test", database_url=app_url, cookie_secure=False)) if rerun == 2 else engine
            run_reminders(eng, POLICY, clock)  # run again; the third time on a brand-new engine = a restart
            if eng is not engine:
                eng.dispose()
        assert len(reminders(admin, editor.id, ms)) == want_editor, f"editor after step {n}"
        assert len(reminders(admin, eic.id, ms)) == want_eic, f"EiC after step {n}"
    assert steps(admin, ms) == {"T-3": True, "T": True, "T+1": True, "T+3": True, "T+7": True}
    subjects = reminders(admin, editor.id, ms)
    assert (
        subjects[0].startswith("Reminder: ")
        and subjects[1].startswith("Due today: ")
        and subjects[2].startswith("Overdue: ")
    )
    assert reminders(admin, eic.id, ms)[1].startswith("ESCALATION to Editor-in-Chief: ")
    # the author hears nothing about an editor's deadline, and every send is on the audit trail
    assert reminders(admin, author.id, ms) == []
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'reminder.sent' AND entity = %s", (f"manuscript:{ms}",)
        ).fetchone()[0]
        == 5
    )  # type: ignore[index]
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE 'Reminder:%%'", (editor.id,)
        ).fetchone()[0]
        == 1
    )  # type: ignore[index]


def test_a_worker_that_was_down_sends_the_latest_step_only(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    due = due_of(admin, ms, 7)
    run_reminders(engine, POLICY, due + 8 * DAY)  # first run ever, eight days late
    assert reminders(admin, editor.id, ms) == []
    assert len(reminders(admin, eic.id, ms)) == 1 and reminders(admin, eic.id, ms)[0].startswith("ESCALATION")
    assert steps(admin, ms) == {"T-3": False, "T": False, "T+1": False, "T+3": False, "T+7": True}  # skipped, recorded
    run_reminders(engine, POLICY, due + 9 * DAY)
    assert len(reminders(admin, eic.id, ms)) == 1 and reminders(admin, editor.id, ms) == []


def test_simultaneous_workers_send_each_step_once(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    clock = due_of(admin, ms, 7)
    barrier = threading.Barrier(4)
    errors: list[Exception] = []

    def go() -> None:
        barrier.wait()
        try:
            run_reminders(engine, POLICY, clock)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert len(reminders(admin, editor.id, ms)) == 1  # T (T-3 was skipped on catch-up), not four times
    assert steps(admin, ms) == {"T-3": False, "T": True}


def test_a_crash_between_the_record_and_the_message_leaves_neither(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    clock = due_of(admin, ms, 7)
    real = worker_mod._deliver_reminder

    def dying(conn: object, row: object, *a: object, **k: object) -> int:
        if str(row.id) == ms:  # type: ignore[attr-defined]
            raise RuntimeError("process killed")
        return real(conn, row, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(worker_mod, "_deliver_reminder", dying)
    assert run_reminders(engine, POLICY, clock)["errors"] >= 1
    assert steps(admin, ms) == {} and reminders(admin, editor.id, ms) == []  # rolled back together
    monkeypatch.setattr(worker_mod, "_deliver_reminder", real)
    run_reminders(engine, POLICY, clock)
    assert len(reminders(admin, editor.id, ms)) == 1 and steps(admin, ms)["T"] is True


def test_an_extension_starts_a_fresh_ladder_for_the_new_due_date(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    due = due_of(admin, ms, 7)
    run_reminders(engine, POLICY, due - 3 * DAY)
    assert len(reminders(admin, editor.id, ms)) == 1
    r = editor.post(
        f"/manuscripts/{ms}/deadlines/decision/extension", json={"days": 5, "reason": "Awaiting a late report."}
    )
    assert r.status_code == 201, r.text
    run_reminders(engine, POLICY, due - 3 * DAY)  # the old T-3 is no longer T-3
    run_reminders(engine, POLICY, due)  # and the old due date is no longer due
    assert len(reminders(admin, editor.id, ms)) == 1
    run_reminders(engine, POLICY, due + 2 * DAY)  # new due = due + 5d, so new T-3
    assert len(reminders(admin, editor.id, ms)) == 2
    run_reminders(engine, POLICY, due + 5 * DAY)
    assert len(reminders(admin, editor.id, ms)) == 3


def test_reviewer_reminders_carry_no_manuscript_details_and_never_reach_the_author(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid = revs[0]
    tracking = admin.execute("SELECT tracking_no FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]  # type: ignore[index]
    title = admin.execute("SELECT title FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]  # type: ignore[index]
    rv_name = admin.execute("SELECT name FROM users WHERE id = %s", (rv.id,)).fetchone()[0]  # type: ignore[index]
    due = admin.execute("SELECT due_at FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0]
    for off in (-3, 0, 1, 3, 7):
        run_reminders(engine, POLICY, due + off * DAY)
    mine = admin.execute(
        "SELECT subject, body FROM email_outbox WHERE to_user_id = %s AND template = 'reminder' ORDER BY id", (rv.id,)
    ).fetchall()
    assert [s for s, _ in mine] == ["Reminder: Review report", "Due today: Review report", "Overdue: Review report"]
    for subject, body in mine:  # the reviewer's own reminder: no tracking number, no title
        assert tracking not in subject + body and (not title or title not in body)
    handler = admin.execute(
        "SELECT subject, body FROM email_outbox WHERE to_user_id = %s AND template = 'reminder' AND body LIKE %s ORDER BY id",
        (editor.id, f"%{tracking}%"),
    ).fetchall()
    assert len(handler) == 1 and tracking in handler[0][0]  # T+3 -> handling editor, with the tracking number
    escal = admin.execute(
        "SELECT subject, body FROM email_outbox WHERE to_user_id = %s AND template = 'reminder' AND body LIKE %s ORDER BY id",
        (eic.id, f"%{tracking}%"),
    ).fetchall()
    assert len(escal) == 1 and escal[0][0].startswith("ESCALATION")
    for subject, body in handler + escal:  # staff learn WHICH item is late, never WHO is late
        assert rv_name not in subject + body and rv.email not in subject + body
    # the author is told nothing about reviewers' deadlines, anywhere
    assert reminders(admin, author.id, ms) == []
    assert not admin.execute(
        "SELECT 1 FROM notifications WHERE user_id = %s AND text ILIKE '%%review%%'", (author.id,)
    ).fetchall()


def test_an_authors_revision_deadline_climbs_the_ladder(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    r = editor.post(f"/manuscripts/{ms}/decision", json={"type": "minor", "letter": LETTER})
    assert r.status_code == 200, r.text
    assert state_of(admin, ms) == "MINOR_REVISION"
    due = due_of(admin, ms, 14)
    for off in (-3, 0, 1, 3, 7):
        run_reminders(engine, POLICY, due + off * DAY)
    assert len(reminders(admin, author.id, ms)) == 3  # T-3, T, T+1
    assert (
        len(reminders(admin, editor.id, ms)) == 1
    )  # T+3 (the earlier decision-stage ladder never started: nobody ran it)
    assert reminders(admin, editor.id, ms)[0].startswith("Overdue 3 days (editor notified): ")
    assert reminders(admin, eic.id, ms)[-1].startswith("ESCALATION")


def test_a_second_round_gets_its_own_ladder_even_with_the_same_deadline_length(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor, _rv, _aid = decision_pending(app, admin, author, eic)
    assert editor.post(f"/manuscripts/{ms}/decision", json={"type": "minor", "letter": LETTER}).status_code == 200
    due1 = due_of(admin, ms, 14)
    run_reminders(engine, POLICY, due1 - 3 * DAY)
    assert len(reminders(admin, author.id, ms)) == 1
    # the author revised, the editor asked for minor changes AGAIN: round 2, a new stage start, the same 14 days
    admin.execute(
        "UPDATE manuscripts SET round = 2, state_entered_at = state_entered_at + interval '30 days' WHERE id = %s",
        (ms,),
    )
    due2 = due_of(admin, ms, 14)
    assert due2 == due1 + 30 * DAY
    run_reminders(engine, POLICY, due2 - 3 * DAY)
    assert len(reminders(admin, author.id, ms)) == 2, "round 2 must not be silenced by round 1's record"


def test_unanswered_invitations_expire_and_the_paper_moves_on(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, engine: Engine
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    a, b = make_reviewer(app, admin), make_reviewer(app, admin)
    _aid_a, tok_a = invite(admin, editor, ms, a)
    aid_b, tok_b = invite(admin, editor, ms, b)
    assert accept(a, tok_a).status_code == 200
    assert state_of(admin, ms) == "REVIEWERS_INVITED"  # one confirmed, one still pending: the paper waits
    invited = admin.execute("SELECT invited_at FROM review_assignments WHERE id = %s", (aid_b,)).fetchone()[0]  # type: ignore[index]
    assert run_expiry(engine, POLICY, invited + 2 * DAY)["expired_invitations"] == 0  # not yet (5-day window)
    assert run_expiry(engine, POLICY, invited + 6 * DAY)["expired_invitations"] == 1
    assert (
        admin.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid_b,)).fetchone()[0] == "expired"
    )  # type: ignore[index]
    assert state_of(admin, ms) == "IN_REVIEW"  # nobody left to wait for
    assert (
        admin.execute(
            "SELECT count(*) FROM timeline_events WHERE manuscript_id = %s AND to_state = 'IN_REVIEW' AND actor_role = 'system'",
            (ms,),
        ).fetchone()[0]
        == 1
    )  # type: ignore[index]
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'review.expire' AND entity = %s", (f"review:{aid_b}",)
        ).fetchone()[0]
        == 1
    )  # type: ignore[index]
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%expired without an answer%%'",
            (editor.id,),
        ).fetchone()[0]
        == 1
    )  # type: ignore[index]
    # the dead link is dead, and a second run does nothing
    from tests.reviewhelpers import anon

    r = anon(app).post("/api/v1/reviews/invitations/respond", json={"token": tok_b, "accept": False})
    assert r.status_code == 400
    assert run_expiry(engine, POLICY, invited + 7 * DAY)["expired_invitations"] == 0


def test_worker_records_work_and_failures_and_respects_the_advisory_lock(
    app: object,
    admin: psycopg.Connection,
    author: Actor,
    eic: Actor,
    engine: Engine,
    app_url: str,
    storage,
    scanner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(env="test", database_url=app_url, cookie_secure=False)
    w = Worker(engine, settings, POLICY, MemoryTransport(), storage, scanner)
    admin.execute("DELETE FROM job_runs")
    w.tick(force=True)
    beat = admin.execute("SELECT ok FROM job_runs WHERE job = 'heartbeat'").fetchall()
    assert beat == [(True,)]  # exactly one heartbeat row, however many ticks
    w.tick(force=True)
    assert admin.execute("SELECT count(*) FROM job_runs WHERE job = 'heartbeat'").fetchone()[0] == 1  # type: ignore[index]
    # a run that did something leaves a row; an idle one leaves nothing
    uid = make_account(admin, "author")["id"]
    queue_rows(admin, uid, "someone@example.org")
    out = w.run_job("mail", datetime.now(UTC) + timedelta(days=500))
    assert out is not None and out["sent"] >= 1
    row = admin.execute("SELECT ok, result FROM job_runs WHERE job = 'mail'").fetchone()
    assert row is not None and row[0] is True and row[1]["sent"] >= 1
    # another worker holds the lock -> skipped, not run twice
    import zlib

    key = zlib.crc32(b"jeted-job:mail")
    other = psycopg.connect(admin.info.dsn.replace("password=", "password="), autocommit=True) if False else None  # noqa: F841
    with psycopg.connect(str(admin.info.dsn), autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (key,))
        assert w.run_job("mail") is None
        holder.execute("SELECT pg_advisory_unlock(%s)", (key,))
    assert w.run_job("mail") is not None

    # a failing job is recorded without leaking its message, and the loop survives
    def boom(self: Worker, now: datetime) -> dict[str, object]:
        return {"mail": lambda: (_ for _ in ()).throw(RuntimeError("secret detail"))}

    monkeypatch.setattr(Worker, "jobs", boom)
    assert w.run_job("mail") == {}
    failed = admin.execute("SELECT ok, error, result FROM job_runs WHERE job = 'mail' AND ok = false").fetchone()
    assert failed == (False, "RuntimeError", {})


def test_pending_scans_are_retried_by_the_worker(
    app: object, admin: psycopg.Connection, author: Actor, engine: Engine, scanner, storage
) -> None:
    from tests.docfiles import make_docx

    ms = author.new_draft()
    scanner.down = True
    r = author.upload(ms, make_docx(body="Waiting for the scanner"), "p.docx")
    assert r.status_code == 201 and r.json()["scan"] == "pending"
    scanner.down = False
    got = run_rescan(engine, storage, scanner)
    assert got["clean"] >= 1
    assert (
        admin.execute("SELECT scan::text FROM manuscript_files WHERE id = %s", (r.json()["id"],)).fetchone()[0]
        == "clean"
    )  # type: ignore[index]
