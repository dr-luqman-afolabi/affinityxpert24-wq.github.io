"""B3: screening, assignment (+COI), desk rejection, decisions, revisions/rounds, withdrawal, correspondence, deadlines. Needs PostgreSQL 16."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator

import psycopg
import pytest

from app.config import Settings
from app.main import create_app
from app.policy import get_policy
from app.storage import LocalStorage
from tests.docfiles import make_docx
from tests.subhelpers import Actor, ToggleScanner, advance, fill_draft, state_of

LETTER = "Thank you for your submission. We have carefully considered it and our decision follows below."


@pytest.fixture(scope="module")
def storage(tmp_path_factory: pytest.TempPathFactory) -> LocalStorage:
    return LocalStorage(tmp_path_factory.mktemp("objects"))


@pytest.fixture(scope="module")
def scanner() -> ToggleScanner:
    return ToggleScanner()


@pytest.fixture(scope="module")
def app(app_url: str, storage: LocalStorage, scanner: ToggleScanner) -> Iterator[object]:
    a = create_app(
        Settings(env="test", database_url=app_url, cookie_secure=False),
        dataclasses.replace(get_policy()),
        storage,
        scanner,
    )
    yield a
    a.state.engine.dispose()


@pytest.fixture(autouse=True)
def _scanner_up(scanner: ToggleScanner) -> None:
    scanner.down = False


@pytest.fixture()
def author(app: object, admin: psycopg.Connection) -> Actor:
    return Actor(app, admin, "author")


@pytest.fixture()
def eic(app: object, admin: psycopg.Connection) -> Actor:
    return Actor(app, admin, "eic")


def submit_new(author: Actor, **kw: object) -> str:
    ms = author.new_draft()
    fill_draft(author, ms, **kw)  # type: ignore[arg-type]
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200, r.text
    return ms


def screened(author: Actor, eic: Actor) -> str:
    """A manuscript through submission and human screening, waiting for an editor."""
    ms = submit_new(author)
    r = eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True, "similarity": 8})
    assert r.status_code == 200, r.text
    return ms


def assigned(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> tuple[str, Actor]:
    ms = screened(author, eic)
    editor = Actor(app, admin, "editor")
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(editor.id)})
    assert r.status_code == 200, r.text
    return ms, editor


def deciding(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> tuple[str, Actor]:
    """Through assignment and (simulated, B4) peer review to the decision stage."""
    ms, editor = assigned(app, admin, author, eic)
    advance(app, admin, ms, "REVIEWERS_INVITED", "editor", editor.id)
    advance(app, admin, ms, "IN_REVIEW", "system")
    assert (
        editor.post(f"/manuscripts/{ms}/to-decision").status_code == 200
    )  # no body at all: the contract says optional
    return ms, editor


def code(r: object) -> str:
    return str(r.json()["code"])  # type: ignore[attr-defined]


# ============================================================== screening
def test_screening_is_a_human_act_and_gates_assignment(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = submit_new(author)  # the automatic technical check moved it to editorial screening, but nobody has screened it
    editor = Actor(app, admin, "editor")
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(editor.id)})
    assert (r.status_code, code(r)) == (409, "screening_required")
    assert eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": False}).status_code == 422
    assert (
        eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True, "similarity": 101}).status_code
        == 422
    )
    office = Actor(app, admin, "office")
    r = office.post(
        f"/manuscripts/{ms}/screening", json={"scope": True, "format": True, "similarity": 12.5, "notes": "Checked."}
    )
    assert r.status_code == 200 and r.json()["screening"]["similarity"] == 12.5
    d = eic.get(f"/manuscripts/{ms}").json()
    assert d["screening"]["by"] == str(office.id) and d["state"] == "EDITORIAL_SCREENING"
    assert "screening" not in author.get(f"/manuscripts/{ms}").json()  # internal notes are not shown to the author
    assert eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(editor.id)}).status_code == 200


def test_screening_permissions_and_visibility(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = submit_new(author)
    body = {"scope": True, "format": True}
    assert author.post(f"/manuscripts/{ms}/screening", json=body).status_code == 403
    assert (
        Actor(app, admin, "editor").post(f"/manuscripts/{ms}/screening", json=body).status_code == 404
    )  # not assigned: cannot even see it
    assert Actor(app, admin, "admin").post(f"/manuscripts/{ms}/screening", json=body).status_code == 403
    assert eic.post(f"/manuscripts/{uuid_zero()}/screening", json=body).status_code == 404


def uuid_zero() -> str:
    return "00000000-0000-0000-0000-000000000001"


def test_held_submission_is_released_by_a_person_not_by_office(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = author.new_draft()
    fill_draft(author, ms, docx=make_docx(body="Written by Amina Uwase of the University of Kigali."))
    assert author.post(f"/manuscripts/{ms}/submit").json()["technical_check"] == "held"
    assert state_of(admin, ms) == "TECHNICAL_CHECK"
    body = {"scope": True, "format": True, "similarity": 5}
    r = Actor(app, admin, "office").post(f"/manuscripts/{ms}/screening", json=body)
    assert (r.status_code, code(r)) == (403, "forbidden")  # office may not move a held submission on
    assert state_of(admin, ms) == "TECHNICAL_CHECK"
    r = eic.post(f"/manuscripts/{ms}/screening", json=body)
    assert r.status_code == 200 and state_of(admin, ms) == "EDITORIAL_SCREENING"
    roles = [t["actor_role"] for t in author.get(f"/manuscripts/{ms}").json()["timeline"]]
    assert roles[-1] == "eic"  # the release is attributed to a person


def test_return_to_author_keeps_the_tracking_number(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = author.new_draft()
    fill_draft(author, ms, docx=make_docx(body="Written by Amina Uwase of the University of Kigali."))
    first = author.post(f"/manuscripts/{ms}/submit").json()
    assert first["technical_check"] == "held"
    assert eic.post(f"/manuscripts/{ms}/return-to-author", json={"reason": "short"}).status_code == 422
    r = eic.post(
        f"/manuscripts/{ms}/return-to-author", json={"reason": "The body text names the authors; please anonymise it."}
    )
    assert r.status_code == 200 and state_of(admin, ms) == "DRAFT"
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_user_id = %s AND template = 'returned_to_author'", (author.id,)
        ).fetchone()[0]
        == 1
    )
    thread = author.get(f"/manuscripts/{ms}/messages").json()["items"]
    assert thread[-1]["from"] == "editorial" and "anonymise" in thread[-1]["body"]
    # the author fixes it and resubmits: SAME number, no second received_at
    assert author.upload(ms, make_docx(body="An anonymised study of enterprise growth.")).status_code == 201
    again = author.post(f"/manuscripts/{ms}/submit").json()
    assert again["tracking_no"] == first["tracking_no"] and again["technical_check"] == "passed"
    assert admin.execute("SELECT count(*) FROM tracking_sequences").fetchone()[0] >= 1
    assert "DRAFT" in [t["to_state"] for t in author.get(f"/manuscripts/{ms}").json()["timeline"]]
    # the editor cannot return something that is not held
    assert (
        eic.post(f"/manuscripts/{ms}/return-to-author", json={"reason": "Trying this again please."}).status_code == 409
    )


# ============================================================== assignment and conflicts
def test_assignment_happy_path_and_reassignment(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = screened(author, eic)
    first, second = Actor(app, admin, "editor"), Actor(app, admin, "editor")
    assert first.get(f"/manuscripts/{ms}").status_code == 404  # before assignment an editor cannot see it
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(first.id)})
    assert r.status_code == 200 and r.json()["reassigned"] is False
    assert state_of(admin, ms) == "EDITOR_ASSIGNED"
    assert first.get(f"/manuscripts/{ms}").status_code == 200  # now it is theirs
    assert admin.execute("SELECT count(*) FROM notifications WHERE user_id = %s", (first.id,)).fetchone()[0] == 1
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_user_id = %s AND template = 'editor_assigned'", (first.id,)
        ).fetchone()[0]
        == 1
    )
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(second.id)})
    assert r.status_code == 200 and r.json()["reassigned"] is True
    assert first.get(f"/manuscripts/{ms}").status_code == 404 and second.get(f"/manuscripts/{ms}").status_code == 200
    assert state_of(admin, ms) == "EDITOR_ASSIGNED"  # reassignment is not a state change
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'ms.assign_editor' AND entity = %s", (f"manuscript:{ms}",)
        ).fetchone()[0]
        == 2
    )


def test_assignment_refuses_conflicts(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms = screened(author, eic)
    same_inst = Actor(app, admin, "editor")  # make_account puts everyone at "Test University"
    author.put(
        f"/manuscripts/{ms}/authors", json={"authors": []}
    )  # a submitted manuscript is locked: arrange the clash in the DB instead
    admin.execute("UPDATE manuscript_authors SET affiliation = 'Test University' WHERE manuscript_id = %s", (ms,))
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(same_inst.id)})
    assert (r.status_code, code(r)) == (409, "conflict_of_interest")
    assert any("institution" in x for x in r.json()["reasons"])
    # an editor who IS an author (matched by e-mail)
    mate = Actor(app, admin, "editor")
    admin.execute(
        "UPDATE manuscript_authors SET email = %s, affiliation = 'Elsewhere' WHERE manuscript_id = %s", (mate.email, ms)
    )
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(mate.id)})
    assert code(r) == "conflict_of_interest" and "is listed as an author" in r.json()["reasons"]
    # the submitter
    admin.execute(
        "INSERT INTO journal_roles (user_id, journal_id, role) SELECT %s, journal_id, 'editor' FROM manuscripts WHERE id = %s ON CONFLICT DO NOTHING",
        (author.id, ms),
    )
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(author.id)})
    assert "is the submitter" in r.json()["reasons"]
    assert state_of(admin, ms) == "EDITORIAL_SCREENING"  # nothing changed
    # not an editor at all, or unknown
    assert (
        code(eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(Actor(app, admin, "author").id)}))
        == "not_an_editor"
    )
    assert eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": uuid_zero()}).status_code == 422
    assert eic.post(f"/manuscripts/{ms}/assign-editor", json={}).status_code == 422


def test_an_editor_cannot_act_on_a_manuscript_they_authored_a_part_of(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = screened(author, eic)
    bystander = Actor(app, admin, "eic")
    admin.execute("UPDATE manuscript_authors SET email = %s WHERE manuscript_id = %s", (bystander.email, ms))
    r = bystander.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True})
    assert (r.status_code, code(r)) == (409, "conflict_of_interest")
    assert bystander.post(f"/manuscripts/{ms}/desk-reject", json={"letter": LETTER}).status_code == 409


# ============================================================== desk rejection
def test_desk_rejection(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms = screened(author, eic)
    assert eic.post(f"/manuscripts/{ms}/desk-reject", json={"letter": "too short"}).status_code == 422
    assert author.post(f"/manuscripts/{ms}/desk-reject", json={"letter": LETTER}).status_code == 403
    r = eic.post(f"/manuscripts/{ms}/desk-reject", json={"letter": LETTER})
    assert r.status_code == 200 and state_of(admin, ms) == "REJECTED"
    d = author.get(f"/manuscripts/{ms}").json()
    assert [(x["type"], x["letter"]) for x in d["decisions"]] == [("desk_reject", LETTER)]
    assert (
        admin.execute(
            "SELECT body FROM email_outbox WHERE to_user_id = %s AND template = 'decision_desk_reject'", (author.id,)
        ).fetchone()[0]
        == LETTER
    )
    assert (
        code(eic.post(f"/manuscripts/{ms}/desk-reject", json={"letter": LETTER})) == "wrong_state"
    )  # final: nothing more can be done
    assert code(eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True})) == "wrong_state"
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute(
            "UPDATE editorial_decisions SET letter = 'edited after the fact, quietly...' WHERE manuscript_id = %s",
            (ms,),
        )


# ============================================================== decisions
def test_decision_flow_and_letters(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = deciding(app, admin, author, eic)
    assert state_of(admin, ms) == "DECISION_PENDING"
    assert editor.post(f"/manuscripts/{ms}/decision", json={"type": "maybe", "letter": LETTER}).status_code == 422
    assert editor.post(f"/manuscripts/{ms}/decision", json={"type": "major", "letter": "short"}).status_code == 422
    assert author.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER}).status_code == 403
    assert (
        Actor(app, admin, "editor")
        .post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER})
        .status_code
        == 404
    )
    r = editor.post(f"/manuscripts/{ms}/decision", json={"type": "major", "letter": LETTER})
    assert r.status_code == 200 and r.json()["state"] == "MAJOR_REVISION"
    mail = admin.execute(
        "SELECT body FROM email_outbox WHERE to_user_id = %s AND template = 'decision'", (author.id,)
    ).fetchone()[0]
    assert LETTER in mail and "30 days" in mail  # the author is told how long the revision may take
    d = author.get(f"/manuscripts/{ms}").json()
    assert d["decisions"][0]["type"] == "major" and d["decisions"][0]["round"] == 1
    assert code(editor.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER})) == "wrong_state"


@pytest.mark.parametrize(
    ("kind", "state"), [("minor", "MINOR_REVISION"), ("reject", "REJECTED"), ("accept", "IN_PRODUCTION")]
)
def test_each_decision_type(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, kind: str, state: str
) -> None:
    ms, editor = deciding(app, admin, author, eic)
    r = editor.post(f"/manuscripts/{ms}/decision", json={"type": kind, "letter": LETTER})
    assert r.status_code == 200 and r.json()["state"] == state
    if kind == "accept":  # the one mechanical follow-up automation may do
        assert [t["actor_role"] for t in author.get(f"/manuscripts/{ms}").json()["timeline"]][-2:] == [
            editor_role(admin, editor),
            "system",
        ]


def editor_role(admin: psycopg.Connection, a: Actor) -> str:
    return str(
        admin.execute(
            "SELECT actor_role FROM timeline_events WHERE actor_id = %s ORDER BY id DESC LIMIT 1", (a.id,)
        ).fetchone()[0]
    )


def test_automation_off_leaves_an_accepted_paper_waiting(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    admin.execute(
        "UPDATE journals SET settings = jsonb_build_object('automation', jsonb_build_object('autoProduction', false)) WHERE code = 'JETED'"
    )
    try:
        ms, editor = deciding(app, admin, author, eic)
        assert (
            editor.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER}).json()["state"]
            == "ACCEPTED"
        )
    finally:
        admin.execute("UPDATE journals SET settings = '{}'::jsonb WHERE code = 'JETED'")


def test_decision_needs_the_decision_stage(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = assigned(app, admin, author, eic)
    assert (
        code(editor.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER})) == "wrong_state"
    )  # cannot accept without review
    assert code(editor.post(f"/manuscripts/{ms}/to-decision", json={})) == "wrong_state"
    assert state_of(admin, ms) == "EDITOR_ASSIGNED"


# ============================================================== revisions and rounds
def test_revision_round_trip(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = deciding(app, admin, author, eic)
    editor.post(f"/manuscripts/{ms}/decision", json={"type": "minor", "letter": LETTER})
    resp = {"response": "We addressed every point raised by the reviewers in the revised manuscript."}
    r = author.post(f"/manuscripts/{ms}/revision", json=resp)
    assert (r.status_code, code(r)) == (422, "revision_file_missing")
    assert author.patch(f"/manuscripts/{ms}", json={"abstract": "x" * 60}).status_code == 200  # metadata may be revised
    r = author.upload(ms, make_docx(body="The revised study of enterprise growth."))
    assert r.status_code == 201 and r.json()["version"] == 2
    rows = admin.execute(
        "SELECT kind::text, version, round FROM manuscript_files WHERE manuscript_id = %s ORDER BY round, kind, version",
        (ms,),
    ).fetchall()
    assert rows == [("manuscript", 1, 1), ("reviewer_copy", 1, 1), ("manuscript", 2, 2), ("reviewer_copy", 2, 2)]
    assert editor.post(f"/manuscripts/{ms}/revision", json=resp).status_code == 403
    assert Actor(app, admin, "author").post(f"/manuscripts/{ms}/revision", json=resp).status_code == 404
    assert author.post(f"/manuscripts/{ms}/revision", json={"response": "too short"}).status_code == 422
    r = author.post(f"/manuscripts/{ms}/revision", json=resp)
    assert r.status_code == 200 and r.json()["round"] == 2 and r.json()["technical_check"] == "passed"
    d = author.get(f"/manuscripts/{ms}").json()
    assert (d["state"], d["round"]) == ("REVISION_SUBMITTED", 2)
    assert d["revision_responses"][0]["round"] == 2
    assert author.patch(f"/manuscripts/{ms}", json={"title": "after submission"}).status_code == 409  # locked again
    assert author.upload(ms, make_docx(body="late change")).status_code == 409
    assert code(author.post(f"/manuscripts/{ms}/revision", json=resp)) == "wrong_state"
    # round 2 decision, without a new review round
    assert editor.post(f"/manuscripts/{ms}/to-decision", json={}).status_code == 200
    editor.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER})
    assert [(x["round"], x["type"]) for x in author.get(f"/manuscripts/{ms}").json()["decisions"]] == [
        (1, "minor"),
        (2, "accept"),
    ]


def test_revision_waits_for_the_scan(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, scanner: ToggleScanner
) -> None:
    ms, editor = deciding(app, admin, author, eic)
    editor.post(f"/manuscripts/{ms}/decision", json={"type": "minor", "letter": LETTER})
    scanner.down = True
    assert author.upload(ms, make_docx(body="Revised text")).json()["scan"] == "pending"
    r = author.post(
        f"/manuscripts/{ms}/revision", json={"response": "We addressed every point raised in this revised version."}
    )
    assert (r.status_code, code(r)) == (409, "scan_pending")


def test_withdrawal(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = assigned(app, admin, author, eic)
    assert author.post(f"/manuscripts/{ms}/withdraw", json={"reason": ""}).status_code == 422
    assert (
        Actor(app, admin, "author").post(f"/manuscripts/{ms}/withdraw", json={"reason": "not mine"}).status_code == 404
    )
    assert editor.post(f"/manuscripts/{ms}/withdraw", json={"reason": "not mine"}).status_code == 403
    r = author.post(f"/manuscripts/{ms}/withdraw", json={"reason": "Submitted elsewhere"})
    assert r.status_code == 200 and state_of(admin, ms) == "WITHDRAWN"
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%withdrawn%%'", (editor.id,)
        ).fetchone()[0]
        == 1
    )
    assert code(author.post(f"/manuscripts/{ms}/withdraw", json={"reason": "again"})) == "illegal_transition"
    done, ed2 = deciding(app, admin, author, eic)
    ed2.post(f"/manuscripts/{done}/decision", json={"type": "accept", "letter": LETTER})
    assert (
        code(author.post(f"/manuscripts/{done}/withdraw", json={"reason": "too late"})) == "illegal_transition"
    )  # accepted work cannot be withdrawn here


# ============================================================== correspondence
def test_correspondence(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    draft = author.new_draft()
    assert code(author.post(f"/manuscripts/{draft}/messages", json={"body": "hello"})) == "not_submitted"
    ms, editor = assigned(app, admin, author, eic)
    assert author.post(f"/manuscripts/{ms}/messages", json={"body": "   "}).status_code == 422
    assert author.post(f"/manuscripts/{ms}/messages", json={"body": "x" * 10001}).status_code == 422
    assert author.post(f"/manuscripts/{ms}/messages", json={"body": "When will review begin?"}).status_code == 201
    assert (
        editor.post(f"/manuscripts/{ms}/messages", json={"body": "Reviewers are being invited this week."}).status_code
        == 201
    )
    thread = author.get(f"/manuscripts/{ms}/messages").json()["items"]
    assert [(m["from"], m["mine"]) for m in thread] == [("author", True), ("editorial", False)]
    assert [m["from"] for m in editor.get(f"/manuscripts/{ms}/messages").json()["items"]] == ["author", "editorial"]
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%message from the author%%'",
            (editor.id,),
        ).fetchone()[0]
        == 1
    )
    mail = admin.execute(
        "SELECT body FROM email_outbox WHERE to_user_id = %s AND template = 'editorial_message'", (author.id,)
    ).fetchone()
    assert mail[0] == "Reviewers are being invited this week."
    # who may not take part
    for role in ("admin", "reviewer", "integrity", "production"):
        who = Actor(app, admin, role)
        assert who.get(f"/manuscripts/{ms}/messages").status_code in (403, 404), role
        assert who.post(f"/manuscripts/{ms}/messages", json={"body": "hi"}).status_code in (403, 404), role
    assert Actor(app, admin, "author").get(f"/manuscripts/{ms}/messages").status_code == 404
    assert (
        Actor(app, admin, "editor").post(f"/manuscripts/{ms}/messages", json={"body": "hi"}).status_code == 404
    )  # unassigned
    # messages are records
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute("DELETE FROM messages WHERE manuscript_id = %s", (ms,))
    # audited without the text
    detail = admin.execute(
        "SELECT detail::text FROM audit_events WHERE action = 'correspondence.send' AND entity = %s",
        (f"manuscript:{ms}",),
    ).fetchall()
    assert len(detail) == 2 and not any("reviewers are being" in d[0].lower() for d in detail)


def test_message_flood_is_limited(author: Actor, eic: Actor) -> None:
    ms = submit_new(author)
    codes = [author.post(f"/manuscripts/{ms}/messages", json={"body": f"note {i}"}).status_code for i in range(22)]
    assert codes[:20] == [201] * 20 and codes[20:] == [429, 429]


# ============================================================== deadlines and extensions
def test_deadlines_follow_the_stage(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms = submit_new(author)
    items = eic.get(f"/manuscripts/{ms}/deadlines").json()["items"]
    assert [(i["key"], i["owner"], i["days"], i["overdue"]) for i in items] == [("screening", "editor", 3, False)]
    eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True})
    assert [(i["key"], i["days"]) for i in author.get(f"/manuscripts/{ms}/deadlines").json()["items"]] == [
        ("assign", 2)
    ]
    ms2, editor = deciding(app, admin, author, eic)
    assert [(i["key"], i["days"]) for i in editor.get(f"/manuscripts/{ms2}/deadlines").json()["items"]] == [
        ("decision", 7)
    ]
    editor.post(f"/manuscripts/{ms2}/decision", json={"type": "major", "letter": LETTER})
    assert [(i["key"], i["owner"], i["days"]) for i in author.get(f"/manuscripts/{ms2}/deadlines").json()["items"]] == [
        ("revision", "author", 30)
    ]
    assert Actor(app, admin, "admin").get(f"/manuscripts/{ms2}/deadlines").status_code == 403
    assert Actor(app, admin, "author").get(f"/manuscripts/{ms2}/deadlines").status_code == 404


def test_overdue_is_computed_from_the_stage_start(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms = submit_new(author)
    admin.execute("UPDATE manuscripts SET received_at = now() - interval '10 days' WHERE id = %s", (ms,))
    item = eic.get(f"/manuscripts/{ms}/deadlines").json()["items"][0]
    assert item["overdue"] is True and item["days"] == 3


def test_extensions(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = deciding(app, admin, author, eic)
    editor.post(f"/manuscripts/{ms}/decision", json={"type": "minor", "letter": LETTER})
    path = f"/manuscripts/{ms}/deadlines/revision/extension"
    assert author.post(path, json={"days": 7, "reason": "Need more time"}).status_code == 403
    assert editor.post(path, json={"days": 0, "reason": "Need more time"}).status_code == 422
    assert editor.post(path, json={"days": 61, "reason": "Need more time"}).status_code == 422
    assert editor.post(path, json={"days": 7, "reason": ""}).status_code == 422
    assert (
        editor.post(
            f"/manuscripts/{ms}/deadlines/nonsense/extension", json={"days": 7, "reason": "Need more time"}
        ).status_code
        == 404
    )
    assert editor.post(path, json={"days": 7, "reason": "Fieldwork delayed"}).json() == {
        "item": "revision",
        "extension_days": 7,
    }
    item = author.get(f"/manuscripts/{ms}/deadlines").json()["items"][0]
    assert (item["days"], item["extension_days"]) == (21, 7)  # 14 + 7
    assert editor.post(path, json={"days": 60, "reason": "Illness in the family"}).status_code == 201  # 67 of 90 used
    assert code(editor.post(path, json={"days": 30, "reason": "Still recovering"})) == "extension_cap"  # 97 > 90


def test_extension_cap_and_audit(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = deciding(app, admin, author, eic)
    editor.post(f"/manuscripts/{ms}/decision", json={"type": "major", "letter": LETTER})
    path = f"/manuscripts/{ms}/deadlines/revision/extension"
    assert editor.post(path, json={"days": 60, "reason": "Illness in the family"}).status_code == 201
    assert editor.post(path, json={"days": 30, "reason": "Still recovering"}).status_code == 201
    r = editor.post(path, json={"days": 1, "reason": "One more day please"})
    assert (r.status_code, code(r)) == (409, "extension_cap")
    assert author.get(f"/manuscripts/{ms}/deadlines").json()["items"][0]["days"] == 120
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'deadline.extend' AND entity = %s", (f"manuscript:{ms}",)
        ).fetchone()[0]
        == 2
    )
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_user_id = %s AND template = 'deadline_extended'", (author.id,)
        ).fetchone()[0]
        == 2
    )
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute("UPDATE deadline_extensions SET days = 1 WHERE manuscript_id = %s", (ms,))
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "INSERT INTO deadline_extensions (manuscript_id, item_key, days, reason, granted_by) VALUES (%s, 'x', 400, 'too long', %s)",
            (ms, editor.id),
        )


def test_new_endpoints_do_not_leak_across_authors(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, _ = deciding(app, admin, author, eic)
    other = Actor(app, admin, "author")
    for method, path, body in (
        ("get", f"/manuscripts/{ms}/messages", None),
        ("post", f"/manuscripts/{ms}/messages", {"body": "hi"}),
        ("get", f"/manuscripts/{ms}/deadlines", None),
        ("post", f"/manuscripts/{ms}/revision", {"response": "x" * 30}),
        ("post", f"/manuscripts/{ms}/withdraw", {"reason": "mine now"}),
    ):
        r = getattr(other, method)(path, **({"json": body} if body else {}))
        assert r.status_code == 404, (method, path)
