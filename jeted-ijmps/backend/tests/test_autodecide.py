"""Automatic decisions (app/autodecide.py, migration 0010): the rule, and what the live system does with it. Needs PostgreSQL 16."""

from __future__ import annotations

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app import autodecide as ad
from app.autodecide import Report, plan
from tests.reviewhelpers import (  # noqa: F401  (fixtures)
    _scanner_up,
    app,
    author,
    eic,
    good_report,
    in_review,
    scanner,
    state_of,
    storage,
)
from tests.subhelpers import Actor


def rep(rec: str, s: int = 4) -> Report:
    return Report(
        rec, {"originality": s, "methodology": s, "significance": s, "clarity": s}, "A real comment on the paper."
    )


# ------------------------------------------------------------------ the rule itself (mirrors J.decisionPlan in the prototype)
@pytest.mark.parametrize(
    ("recs", "score", "round_no", "kind"),
    [
        (["accept", "accept"], 4, 1, "accept"),
        (["reject", "reject"], 2, 1, "reject"),
        (["accept", "minor"], 4, 1, "minor"),
        (["minor", "minor"], 3, 1, "minor"),
        (["minor", "major", "accept"], 4, 1, "major"),
        (["major", "major"], 3, 2, "major"),
    ],
)
def test_agreeing_reports_decide(recs: list[str], score: int, round_no: int, kind: str) -> None:
    p = plan([rep(r, score) for r in recs], round_no)
    assert p.type == kind and p.hold is None and p.why


@pytest.mark.parametrize(
    ("recs", "score", "round_no", "why"),
    [
        (["accept", "reject"], 4, 1, "disagree"),
        (["reject", "major"], 2, 1, "disagree"),
        (["reject", "reject", "minor"], 3, 1, "disagree"),
        (["accept"], 5, 1, "at least 2"),
        ([], 5, 1, "at least 2"),
        (["accept", "accept"], 3, 1, "below"),
        (["accept", "accept"], 5, 3, "round 3"),
        (["reject", "reject"], 1, 3, "round 3"),
    ],
)
def test_anything_contested_thin_or_late_is_held_for_a_human(
    recs: list[str], score: int, round_no: int, why: str
) -> None:
    p = plan([rep(r, score) for r in recs], round_no)
    assert p.type is None and p.hold and why in p.hold


def test_a_reject_is_never_issued_unless_every_report_says_reject() -> None:
    for others in (["accept"], ["minor"], ["major"], ["accept", "minor", "major"]):
        assert plan([rep("reject", 1), *[rep(o, 1) for o in others]], 1).type != "reject"


def test_the_letter_quotes_every_reviewer_and_names_the_office() -> None:
    rs = [rep("minor"), Report("accept", rep("accept").scores, "Second reviewer says this.")]
    text = ad.letter("minor", "why", rs, journal_name="JETED", office="JETED@uok.ac.rw", minor_days=14, major_days=30)
    assert "Reviewer 1" in text and "Reviewer 2" in text and "Second reviewer says this." in text
    assert "JETED@uok.ac.rw" in text and "14 days" in text and "automatically" in text


# ------------------------------------------------------------------ live behaviour
def _switch(admin: psycopg.Connection, **automation: bool) -> None:
    admin.execute("UPDATE journals SET settings = %s WHERE code = 'JETED'", (Jsonb({"automation": automation}),))


def _two_reports(app: object, admin: psycopg.Connection, author: Actor, eic: Actor, r1: str, r2: str, **over: object):
    ms, editor, revs = in_review(app, admin, author, eic, n=2)
    for (rv, aid), rec in zip(revs, (r1, r2), strict=True):
        assert rv.post(f"/reviews/{aid}/report", json=good_report(recommendation=rec, **over)).status_code == 201
    return ms, editor


def test_agreeing_reports_decide_the_paper_and_tell_the_author(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    _switch(admin, autoDecide=True, autoProduction=False)
    ms, _ = _two_reports(app, admin, author, eic, "minor", "accept")
    assert state_of(admin, ms) == "MINOR_REVISION"
    d = admin.execute(
        "SELECT type::text, automatic, decided_by, letter FROM editorial_decisions WHERE manuscript_id = %s", (ms,)
    ).fetchall()
    assert len(d) == 1 and d[0][0] == "minor" and d[0][1] is True and d[0][2] is None and "Reviewer 1" in d[0][3]
    assert (
        admin.execute(
            "SELECT actor_role FROM timeline_events WHERE manuscript_id = %s AND to_state = 'MINOR_REVISION'", (ms,)
        ).fetchone()[0]
        == "system"
    )
    assert admin.execute("SELECT count(*) FROM audit_events WHERE action = 'decision.auto'").fetchone()[0] >= 1
    seen = author.get(f"/manuscripts/{ms}").json()
    assert seen["decisions"][0]["automatic"] is True and seen["decisions"][0]["type"] == "minor"
    assert (
        admin.execute("SELECT count(*) FROM email_outbox WHERE subject LIKE %s", ("Decision on%",)).fetchone()[0] >= 1
    )


def test_unanimous_accept_starts_production_when_that_automation_is_on(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    _switch(admin, autoDecide=True, autoProduction=True)
    ms, _ = _two_reports(
        app,
        admin,
        author,
        eic,
        "accept",
        "accept",
        scores={"originality": 5, "methodology": 4, "significance": 4, "clarity": 5},
    )
    assert state_of(admin, ms) == "IN_PRODUCTION"


def test_a_split_stays_with_the_editor_who_is_told_why(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    _switch(admin, autoDecide=True)
    ms, editor = _two_reports(app, admin, author, eic, "accept", "reject")
    assert state_of(admin, ms) == "DECISION_PENDING"
    assert admin.execute("SELECT count(*) FROM editorial_decisions WHERE manuscript_id = %s", (ms,)).fetchone()[0] == 0
    why = admin.execute(
        "SELECT detail->>'why' FROM audit_events WHERE action = 'decision.auto.held' ORDER BY seq DESC LIMIT 1"
    ).fetchone()[0]
    assert "disagree" in why
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%needs your decision%%'",
            (editor.id,),
        ).fetchone()[0]
        == 1
    )
    # the human can still decide, and that record is by a named person
    assert (
        editor.post(
            f"/manuscripts/{ms}/decision", json={"type": "major", "letter": "A human editor's letter, in full."}
        ).status_code
        == 200
    )
    row = admin.execute(
        "SELECT automatic, decided_by FROM editorial_decisions WHERE manuscript_id = %s", (ms,)
    ).fetchone()
    assert row[0] is False and row[1] is not None


def test_with_the_switch_off_nothing_is_decided_without_an_editor(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    _switch(admin, autoDecide=False)
    ms, _ = _two_reports(app, admin, author, eic, "accept", "accept")
    assert state_of(admin, ms) == "DECISION_PENDING"
    assert admin.execute("SELECT count(*) FROM editorial_decisions WHERE manuscript_id = %s", (ms,)).fetchone()[0] == 0


def test_the_database_keeps_the_decider_honest(admin: psycopg.Connection) -> None:
    for bad in ("true, 'a'", "false, NULL"):
        col = bad.split(", ")
        with pytest.raises(psycopg.Error):
            admin.execute(
                "INSERT INTO editorial_decisions (manuscript_id, round, type, letter, automatic, decided_by) "
                f"SELECT id, 1, 'accept', 'A long enough decision letter.', {col[0]}, "
                + ("(SELECT id FROM users LIMIT 1)" if col[1] == "'a'" else "NULL")
                + " FROM manuscripts LIMIT 1"
            )
