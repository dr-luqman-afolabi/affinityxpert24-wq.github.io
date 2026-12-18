"""B3 exit criterion: no illegal transition is reachable, and every transition = timeline + audit, atomically.

Three independent lines of evidence:
  1. EXHAUSTIVE: every (from_state, to_state, role) triple through the workflow engine behaves exactly as policy.json says,
     and a refusal leaves no trace.
  2. DATABASE: the same rules are enforced by PostgreSQL itself (migration 0005), even for code that bypasses the engine.
  3. RANDOM WALKS (hypothesis): arbitrary sequences of attempts keep the model, the state, the timeline and the audit trail in step.
Needs PostgreSQL 16.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import Connection, text

from app import workflow
from app.config import Settings
from app.db import make_engine
from app.errors import Problem
from app.policy import get_policy
from tests.helpers import journal_id, make_account

POLICY = get_policy()
STATES = sorted(POLICY.states)
ROLES = ["author", "reviewer", "editor", "eic", "office", "production", "admin", "integrity", "system", "public"]
_seq = itertools.count(1)


@pytest.fixture(scope="module")
def db(db_url: str, app_url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("INSERT INTO journals (code, name) VALUES ('JETED', 'JETED') ON CONFLICT DO NOTHING")
        # These tests are about the STATE MACHINE (this module's database is private). "PUBLISHED needs an article" is a
        # publication rule with its own tests (test_publication_db.py); here the engine alone moves SCHEDULED -> PUBLISHED.
        c.execute("ALTER TABLE manuscripts DISABLE TRIGGER published_has_article")
        yield c


@pytest.fixture(scope="module")
def engine_conn(app_url: str, db: psycopg.Connection) -> Iterator[Connection]:
    engine = make_engine(Settings(env="test", database_url=app_url, cookie_secure=False))
    with engine.connect() as c:
        c.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(journal_id(db))})
        c.commit()
        yield c
    engine.dispose()


@pytest.fixture(scope="module")
def submitter(db: psycopg.Connection) -> uuid.UUID:
    return make_account(db, "author")["id"]  # type: ignore[return-value]


def new_ms(db: psycopg.Connection, submitter: uuid.UUID, state: str) -> uuid.UUID:
    """INSERT is the only way to start in an arbitrary state (state UPDATEs are guarded), so tests do exactly that.

    A manuscript in production also gets what migration 0008 requires for its NEXT step: proofs sent (from IN_PRODUCTION) and
    approved by the author (from PROOFING), so these tests keep exercising the engine's rules, not the production gate."""
    ms = db.execute(  # type: ignore[no-any-return]
        "INSERT INTO manuscripts (journal_id, submitter_id, state, tracking_no, title) "
        "VALUES (%s, %s, %s::ms_state, %s, 'T') RETURNING id",
        (journal_id(db), submitter, state, f"JETED-2099-{next(_seq):05d}"),
    ).fetchone()[0]
    if state in ("IN_PRODUCTION", "PROOFING"):
        f = db.execute(
            "INSERT INTO manuscript_files (manuscript_id, kind, version, original_name, size_bytes, sha256, storage_key, scan, uploaded_by) "
            "VALUES (%s, 'galley_pdf', 1, 'g.pdf', 10, repeat('a', 64), %s, 'clean', %s) RETURNING id",
            (ms, f"t/{uuid.uuid4()}", submitter),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO production_records (manuscript_id, proofs_sent_at, proofs_file_id, approved_at, approved_by, approved_file_id) "
            "VALUES (%s, now(), %s, CASE WHEN %s THEN now() END, CASE WHEN %s THEN %s::uuid END, CASE WHEN %s THEN %s::uuid END)",
            (ms, f, state == "PROOFING", state == "PROOFING", submitter, state == "PROOFING", f),
        )
    return ms  # type: ignore[no-any-return]


def trace(db: psycopg.Connection, ms: uuid.UUID) -> tuple[str, int, int]:
    state = db.execute("SELECT state::text FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]
    tl = db.execute("SELECT count(*) FROM timeline_events WHERE manuscript_id = %s", (ms,)).fetchone()[0]
    au = db.execute(
        "SELECT count(*) FROM audit_events WHERE action = 'state.transition' AND entity = %s", (f"manuscript:{ms}",)
    ).fetchone()[0]
    return state, tl, au


def attempt(conn: Connection, ms: uuid.UUID, to: str, role: str) -> Problem | None:
    try:
        workflow.transition(
            conn,
            POLICY,
            manuscript_id=ms,
            to_state=to,
            actor_role=role,
            actor_id=None,
            journal_id=uuid.UUID(conn.execute(text("SELECT current_setting('app.journal_id')")).scalar_one()),
        )
        conn.commit()
    except Problem as exc:
        conn.rollback()
        conn.execute(text("SELECT 1"))  # still usable
        conn.commit()
        return exc
    return None


# ================================================================ 1. exhaustive
def test_every_state_role_triple_matches_policy(
    db: psycopg.Connection, engine_conn: Connection, submitter: uuid.UUID
) -> None:
    checked = allowed_seen = 0
    for frm, to in itertools.product(STATES, STATES):
        edge = to in POLICY.transitions.get(frm, {})
        refused = [r for r in ROLES if not POLICY.can_transition(r, frm, to)]
        allowed = [r for r in ROLES if POLICY.can_transition(r, frm, to)]
        # refusals: one manuscript, every refused role, nothing may change
        ms = new_ms(db, submitter, frm)
        before = trace(db, ms)
        for role in refused:
            err = attempt(engine_conn, ms, to, role)
            assert err is not None, f"{role} must NOT be able to move {frm} -> {to}"
            assert err.status_code == (403 if edge else 409), (frm, to, role, err.status_code)
            checked += 1
        assert trace(db, ms) == before, f"a refused attempt left a trace for {frm} -> {to}"
        # successes: a fresh manuscript per allowed role, each leaves exactly one timeline row and one audit row
        for role in allowed:
            ms = new_ms(db, submitter, frm)
            assert attempt(engine_conn, ms, to, role) is None, f"{role} should be able to move {frm} -> {to}"
            assert trace(db, ms) == (to, 1, 1)
            row = db.execute(
                "SELECT from_state::text, to_state::text, actor_role FROM timeline_events WHERE manuscript_id = %s",
                (ms,),
            ).fetchone()
            assert row == (frm, to, role)
            allowed_seen += 1
    # independent oracle: roles listed on each edge, plus `system` where the allow-list grants it
    expected = sum(
        len(set(roles) | ({"system"} if to in POLICY.system_transitions.get(frm, frozenset()) else set()))
        for frm, tos in POLICY.transitions.items()
        for to, roles in tos.items()
    )
    assert checked > 2500 and allowed_seen == expected


def test_terminal_states_are_final() -> None:
    for state in ("REJECTED", "WITHDRAWN", "PUBLISHED"):
        assert POLICY.transitions.get(state, {}) == {}, state
    assert POLICY.terminal_states >= {"REJECTED", "WITHDRAWN", "PUBLISHED"}


def test_automation_reaches_a_decision_only_from_decision_pending() -> None:
    """Automatic decisions exist (app/autodecide.py), but only as the DECISION_PENDING edges; nothing else in the machine
    lets the system decide, withdraw or assign an editor."""
    decisions = {"ACCEPTED", "MINOR_REVISION", "MAJOR_REVISION", "REJECTED"}
    for frm, tos in POLICY.system_transitions.items():
        if frm != "DECISION_PENDING":
            assert set(tos).isdisjoint(decisions - {"ACCEPTED"} | {"WITHDRAWN", "EDITOR_ASSIGNED"}), frm
    assert set(POLICY.system_transitions["DECISION_PENDING"]) == decisions
    assert "WITHDRAWN" not in {t for ts in POLICY.system_transitions.values() for t in ts}
    assert "EDITOR_ASSIGNED" not in {t for ts in POLICY.system_transitions.values() for t in ts}


# ================================================================ 2. the database enforces it too
def test_database_edge_table_matches_policy(db: psycopg.Connection) -> None:
    edges = {(a, b) for a, b in db.execute("SELECT from_state::text, to_state::text FROM state_transitions")}
    assert edges == {(f, t) for f, ts in POLICY.transitions.items() for t in ts}, (
        "migration 0005 and policy.json drifted: add a migration"
    )


def test_database_refuses_every_illegal_edge(db: psycopg.Connection, submitter: uuid.UUID) -> None:
    refused = 0
    for frm, to in itertools.product(STATES, STATES):
        if frm == to or to in POLICY.transitions.get(frm, {}):
            continue
        ms = new_ms(db, submitter, frm)
        with pytest.raises(psycopg.errors.CheckViolation, match="illegal state transition"):
            db.execute("UPDATE manuscripts SET state = %s::ms_state WHERE id = %s", (to, ms))
        assert trace(db, ms)[0] == frm
        refused += 1
    assert refused == len(STATES) ** 2 - len(STATES) - sum(len(t) for t in POLICY.transitions.values())


def test_database_refuses_a_legal_edge_without_its_records(db: psycopg.Connection, submitter: uuid.UUID) -> None:
    jid = journal_id(db)
    for frm, tos in POLICY.transitions.items():
        for to in tos:
            ms = new_ms(db, submitter, frm)
            with pytest.raises(psycopg.errors.CheckViolation, match="no timeline event"), db.transaction():
                db.execute("UPDATE manuscripts SET state = %s::ms_state WHERE id = %s", (to, ms))
            assert trace(db, ms) == (frm, 0, 0)
    ms = new_ms(db, submitter, "SUBMITTED")
    ev = "INSERT INTO timeline_events (manuscript_id, from_state, to_state, actor_role) VALUES (%s, 'SUBMITTED', 'TECHNICAL_CHECK', 'system')"
    au = "INSERT INTO audit_events (journal_id, actor_role, action, entity) VALUES (%s, 'system', 'state.transition', %s)"
    bad_sets = {
        "timeline but no audit": lambda: db.execute(ev, (ms,)),
        "audit but no timeline": lambda: db.execute(au, (jid, f"manuscript:{ms}")),
        "timeline for a different target": lambda: (
            db.execute(
                "INSERT INTO timeline_events (manuscript_id, from_state, to_state, actor_role) VALUES (%s, 'SUBMITTED', 'WITHDRAWN', 'author')",
                (ms,),
            ),
            db.execute(au, (jid, f"manuscript:{ms}")),
        ),
        "audit for another manuscript": lambda: (
            db.execute(ev, (ms,)),
            db.execute(au, (jid, f"manuscript:{uuid.uuid4()}")),
        ),
        "audit with another action": lambda: (
            db.execute(ev, (ms,)),
            db.execute(au.replace("'state.transition'", "'file.upload'"), (jid, f"manuscript:{ms}")),
        ),
    }
    for label, setup in bad_sets.items():
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            setup()
            db.execute("UPDATE manuscripts SET state = 'TECHNICAL_CHECK' WHERE id = %s", (ms,))
        assert trace(db, ms)[0] == "SUBMITTED", label
    with db.transaction():  # all three together: accepted, atomically
        db.execute(ev, (ms,))
        db.execute(au, (jid, f"manuscript:{ms}"))
        db.execute("UPDATE manuscripts SET state = 'TECHNICAL_CHECK' WHERE id = %s", (ms,))
    assert trace(db, ms) == ("TECHNICAL_CHECK", 1, 1)


def test_the_edge_table_itself_is_immutable(db: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute("INSERT INTO state_transitions VALUES ('PUBLISHED', 'DRAFT') ON CONFLICT DO NOTHING")
        db.execute("DELETE FROM state_transitions WHERE from_state = 'DRAFT'")
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute("UPDATE state_transitions SET to_state = 'PUBLISHED' WHERE from_state = 'DRAFT'")


# ================================================================ atomicity
def test_a_failure_after_the_state_update_rolls_everything_back(
    db: psycopg.Connection, engine_conn: Connection, submitter: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    ms = new_ms(db, submitter, "SUBMITTED")

    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(workflow.audit, "record", boom)
    with pytest.raises(RuntimeError):
        workflow.transition(
            engine_conn,
            POLICY,
            manuscript_id=ms,
            to_state="TECHNICAL_CHECK",
            actor_role="system",
            actor_id=None,
            journal_id=journal_id(db),
        )
    engine_conn.rollback()
    assert trace(db, ms) == ("SUBMITTED", 0, 0)  # neither the state, nor the timeline row, survived


def test_concurrent_identical_attempts_yield_one_winner(
    db: psycopg.Connection, app_url: str, submitter: uuid.UUID
) -> None:
    """A double click / retried request: the second attempt waits on the row lock, then sees the NEW state and is refused."""
    from concurrent.futures import ThreadPoolExecutor

    ms = new_ms(db, submitter, "EDITORIAL_SCREENING")
    engine = make_engine(Settings(env="test", database_url=app_url, cookie_secure=False))
    jid = journal_id(db)

    def go(_: int) -> str:
        with engine.connect() as c:
            c.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)})
            try:
                workflow.transition(
                    c,
                    POLICY,
                    manuscript_id=ms,
                    to_state="EDITOR_ASSIGNED",
                    actor_role="eic",
                    actor_id=None,
                    journal_id=jid,
                )
                c.commit()
                return "won"
            except Problem as exc:
                c.rollback()
                return f"lost:{exc.code}"

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = sorted(ex.map(go, range(8)))
    engine.dispose()
    assert results == ["lost:illegal_transition"] * 7 + ["won"], results
    assert trace(db, ms) == ("EDITOR_ASSIGNED", 1, 1)


# ================================================================ 3. random walks
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(steps=st.lists(st.tuples(st.sampled_from(STATES), st.sampled_from(ROLES)), min_size=1, max_size=30))
def test_random_walks_keep_state_timeline_and_audit_in_step(
    db: psycopg.Connection, engine_conn: Connection, submitter: uuid.UUID, steps: list[tuple[str, str]]
) -> None:
    ms = new_ms(db, submitter, "DRAFT")
    tracking = db.execute("SELECT tracking_no FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]
    model, ok = "DRAFT", []
    for to, role in steps:
        err = attempt(engine_conn, ms, to, role)
        if POLICY.can_transition(role, model, to):
            assert err is None
            ok.append((model, to, role))
            model = to
        else:
            assert err is not None
        if model in POLICY.terminal_states:
            assert POLICY.transitions.get(model, {}) == {}
    state, tl, au = trace(db, ms)
    assert (state, tl, au) == (model, len(ok), len(ok))
    rows = db.execute(
        "SELECT from_state::text, to_state::text, actor_role FROM timeline_events WHERE manuscript_id = %s ORDER BY id",
        (ms,),
    ).fetchall()
    assert rows == ok  # the timeline is exactly the successful walk, in order, each step starting where the last ended
    assert db.execute("SELECT tracking_no FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0] == tracking
