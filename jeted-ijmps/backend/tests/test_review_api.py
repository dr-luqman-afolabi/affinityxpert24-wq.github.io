"""B4: matching, invitations, one-click accept/decline, the reviewer portal, reports, automatic hand-overs, rounds. Needs PostgreSQL 16."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from tests.docfiles import make_docx
from tests.reviewhelpers import (  # noqa: F401  (fixtures)
    LETTER,
    _scanner_up,
    accept,
    anon,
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
    token_for,
)
from tests.subhelpers import Actor


def code(r: Any) -> str:
    try:
        return str(r.json().get("code", ""))
    except ValueError:
        return ""


# ------------------------------------------------------------------ matching
def test_suggestions_rank_by_keywords_flag_conflicts_and_are_logged(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    best = make_reviewer(app, admin, name="Zed Best", keywords=["enterprise", "digital payments", "rwanda"])
    some = make_reviewer(app, admin, name="Amy Some", keywords=["enterprise"])
    none = make_reviewer(app, admin, name="Bob None", keywords=["astronomy"])
    clash = make_reviewer(app, admin, name="Cy Clash", affiliation="University of Kigali", keywords=["enterprise"])
    r = editor.get(f"/manuscripts/{ms}/reviewer-suggestions")
    assert r.status_code == 200 and r.json()["advisory"] is True
    cands = r.json()["candidates"]
    names = [c["name"] for c in cands]
    assert names.index("Zed Best") < names.index("Amy Some") < names.index("Bob None")
    assert names[-1] == "Cy Clash" or cands[-1]["conflicts"]  # conflicted candidates sink, never disappear
    flagged = next(c for c in cands if c["name"] == "Cy Clash")
    assert any("institution" in x for x in flagged["conflicts"])
    assert next(c for c in cands if c["name"] == "Zed Best")["matched_keywords"] == [
        "digital payments",
        "enterprise",
        "rwanda",
    ]
    assert admin.execute(
        "SELECT purpose, model, external FROM ai_invocations WHERE manuscript_id = %s AND actor_id = %s",
        (ms, editor.id),
    ).fetchall() == [("reviewer_matching", "keyword-overlap-v1", False)]
    assert none.id != best.id and some.id != clash.id
    assert author.get(f"/manuscripts/{ms}/reviewer-suggestions").status_code == 403
    assert Actor(app, admin, "editor").get(f"/manuscripts/{ms}/reviewer-suggestions").status_code == 404  # not assigned


# ------------------------------------------------------------------ invitations
def test_invitation_flow_states_and_email(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv = make_reviewer(app, admin)
    aid, token = invite(admin, editor, ms, rv)
    assert state_of(admin, ms) == "REVIEWERS_INVITED"
    # only a hash of the token is stored; the emailed link is the only copy
    stored = admin.execute(
        "SELECT token_hash, assignment_id FROM email_tokens WHERE assignment_id = %s", (aid,)
    ).fetchone()
    assert token.encode() not in bytes(stored[0]) and str(stored[1]) == aid
    mail = admin.execute(
        "SELECT subject, body, to_address FROM email_outbox WHERE to_user_id = %s AND template = 'review_invitation'",
        (rv.id,),
    ).fetchone()
    assert "Digital adoption among small enterprises" in mail[1] and "/review/respond?token=" in mail[1]
    assert (
        "Amina Uwase" not in mail[1] and "University of Kigali" not in mail[1]
    )  # the invitation never names the authors
    # the token is nowhere in the audit trail, and the reviewer's identity is not in the invitation audit text
    assert (
        admin.execute("SELECT count(*) FROM audit_events WHERE detail::text LIKE %s", (f"%{token}%",)).fetchone()[0]
        == 0
    )
    row = admin.execute(
        "SELECT detail::text FROM audit_events WHERE action = 'review.invite' AND entity = %s", (f"review:{aid}",)
    ).fetchone()
    assert str(rv.id) not in row[0] and rv.email not in row[0]
    # roles and states
    assert author.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": str(rv.id)}).status_code == 403
    assert code(editor.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": str(rv.id)})) == "already_invited"
    stranger = Actor(app, admin, "author")
    assert (
        code(editor.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": str(stranger.id)})) == "not_a_reviewer"
    )
    assert editor.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": "nope"}).status_code == 422
    other, _ = assigned(app, admin, author, eic)
    assert state_of(admin, other) == "EDITOR_ASSIGNED"
    early = submit_early(author, eic)
    assert code(eic.post(f"/manuscripts/{early}/invitations", json={"reviewer_id": str(rv.id)})) == "wrong_state"


def submit_early(author: Actor, eic: Actor) -> str:
    from tests.reviewhelpers import submit_new

    ms = submit_new(author)
    assert eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True}).status_code == 200
    return ms


def test_invitation_conflicts_are_refused_with_reasons(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)

    def refused(rv: Actor) -> list[str]:
        r = editor.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": str(rv.id)})
        assert (r.status_code, code(r)) == (409, "conflict_of_interest"), r.text
        return list(r.json()["reasons"])

    same_inst = make_reviewer(app, admin, affiliation="University of Kigali")
    assert any("institution" in x for x in refused(same_inst))
    # a listed author (by email) who also holds the reviewer role
    listed = make_reviewer(app, admin)
    admin.execute("UPDATE manuscript_authors SET email = %s WHERE manuscript_id = %s", (listed.email, ms))
    assert "is listed as an author" in refused(listed)
    # the submitter as a reviewer
    admin.execute(
        "INSERT INTO journal_roles (user_id, journal_id, role) SELECT %s, journal_id, 'reviewer' FROM journal_roles WHERE user_id = %s LIMIT 1",
        (author.id, author.id),
    )
    assert "is the submitter" in refused(author)
    # the handling editor as a reviewer
    admin.execute(
        "INSERT INTO journal_roles (user_id, journal_id, role) SELECT %s, journal_id, 'reviewer' FROM journal_roles WHERE user_id = %s LIMIT 1",
        (editor.id, editor.id),
    )
    assert any("handling editor" in x for x in refused(editor))
    # excluded by the author
    named = make_reviewer(app, admin, name="Quentin Excluded")
    admin.execute(
        "UPDATE manuscripts SET excluded_reviewers = %s WHERE id = %s", ("Quentin Excluded, someone else", ms)
    )
    assert any("asked that this person not be invited" in x for x in refused(named))
    assert admin.execute("SELECT count(*) FROM review_assignments WHERE manuscript_id = %s", (ms,)).fetchone()[0] == 0


def test_workload_availability_and_cooldown(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    rv = make_reviewer(app, admin, max_active=2)
    mss = [assigned(app, admin, author, eic) for _ in range(3)]
    for ms, editor in mss[:2]:
        invite(admin, editor, ms, rv)
    ms3, ed3 = mss[2]
    r = ed3.post(f"/manuscripts/{ms3}/invitations", json={"reviewer_id": str(rv.id)})
    assert (r.status_code, code(r)) == (409, "reviewer_unavailable") and "limit 2" in r.json()["reasons"][0]
    # the cap falls away when a request expires or is declined
    admin.execute(
        "UPDATE review_assignments SET invite_expires_at = now() - interval '1 hour' WHERE reviewer_id = %s AND manuscript_id = %s",
        (rv.id, mss[0][0]),
    )
    assert ed3.post(f"/manuscripts/{ms3}/invitations", json={"reviewer_id": str(rv.id)}).status_code == 201
    off = make_reviewer(app, admin, available=False)
    resting = make_reviewer(app, admin, cooldown_until=datetime.now(UTC).date() + timedelta(days=5))
    for person, word in ((off, "unavailable"), (resting, "resting")):
        r = mss[0][1].post(f"/manuscripts/{mss[0][0]}/invitations", json={"reviewer_id": str(person.id)})
        assert (r.status_code, code(r)) == (409, "reviewer_unavailable") and word in r.json()["reasons"][0]


def test_cap_holds_under_concurrent_invitations(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    """Eight editors invite the same reviewer at once; the cap (3) must hold."""
    rv = make_reviewer(app, admin)
    jobs = [assigned(app, admin, author, eic) for _ in range(8)]

    def clone(a: Actor, port: int) -> TestClient:
        c = TestClient(app, client=("127.0.0.1", port), raise_server_exceptions=False)  # type: ignore[arg-type]
        c.cookies.set("jeted_session", a.c.cookies.get("jeted_session"))
        return c

    def go(i: int) -> int:
        ms, editor = jobs[i]
        c = clone(editor, 43000 + i)
        return c.post(
            f"/api/v1/manuscripts/{ms}/invitations", json={"reviewer_id": str(rv.id)}, headers=editor.h
        ).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(go, range(8)))
    assert sorted(codes) == [201, 201, 201] + [409] * 5, codes
    assert admin.execute("SELECT count(*) FROM review_assignments WHERE reviewer_id = %s", (rv.id,)).fetchone()[0] == 3


# ------------------------------------------------------------------ responding
def test_preview_shows_abstract_only_and_is_throttled(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv = make_reviewer(app, admin)
    _, token = invite(admin, editor, ms, rv)
    c = anon(app)
    r = c.post("/api/v1/reviews/invitations/preview", json={"token": token})
    assert r.status_code == 200
    d = r.json()
    assert d["title"].startswith("Digital adoption") and d["abstract"] and d["keywords"]
    assert not {"authors", "funding", "files", "submitter_id", "handling_editor_id"} & set(d)
    assert "Amina Uwase" not in r.text and "University of Kigali" not in r.text
    assert (
        c.post("/api/v1/reviews/invitations/preview", json={"token": token}).status_code == 200
    )  # looking does not consume
    for _ in range(20):
        assert c.post("/api/v1/reviews/invitations/preview", json={"token": "x" * 40}).status_code == 400
    r = c.post("/api/v1/reviews/invitations/preview", json={"token": token})
    assert (r.status_code, code(r)) == (429, "rate_limited")  # guessing is throttled per address


def test_decline_needs_no_login_and_the_link_is_single_use(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv = make_reviewer(app, admin)
    aid, token = invite(admin, editor, ms, rv)
    c = anon(app)  # no cookie at all
    r = c.post(
        "/api/v1/reviews/invitations/respond", json={"token": token, "accept": False, "reason": "Too busy this term"}
    )
    assert r.status_code == 200 and r.json()["status"] == "declined"
    row = admin.execute("SELECT status::text, decline_reason FROM review_assignments WHERE id = %s", (aid,)).fetchone()
    assert row == ("declined", "Too busy this term")
    # the link is burned in its own right (not merely because the assignment moved on): defence in depth
    burned = admin.execute("SELECT used_at FROM email_tokens WHERE assignment_id = %s", (aid,)).fetchone()
    assert burned is not None and burned[0] is not None
    assert (
        code(c.post("/api/v1/reviews/invitations/respond", json={"token": token, "accept": False})) == "invalid_token"
    )
    assert code(c.post("/api/v1/reviews/invitations/preview", json={"token": token})) == "invalid_token"
    assert state_of(admin, ms) == "REVIEWERS_INVITED"  # nobody else to wait for, nobody confirmed: the editor must act
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%declined%%'", (editor.id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_user_id = %s AND template = 'review_update'", (editor.id,)
        ).fetchone()[0]
        == 1
    )
    audit_row = admin.execute(
        "SELECT actor_role FROM audit_events WHERE action = 'review.decline' AND entity = %s", (f"review:{aid}",)
    ).fetchone()
    assert audit_row == ("reviewer",)
    # the editor can simply invite someone else
    nxt = make_reviewer(app, admin)
    invite(admin, editor, ms, nxt)


def test_accepting_needs_the_invited_account_and_keeps_the_link_valid(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv = make_reviewer(app, admin)
    aid, token = invite(admin, editor, ms, rv)
    c = anon(app)
    r = c.post("/api/v1/reviews/invitations/respond", json={"token": token, "accept": True})
    assert (r.status_code, code(r)) == (401, "login_required")
    wrong = make_reviewer(app, admin)
    r = wrong.post("/reviews/invitations/respond", json={"token": token, "accept": True})
    assert (r.status_code, code(r)) == (403, "wrong_account")
    # a signed-in session without the CSRF header is refused too
    r = rv.c.post("/api/v1/reviews/invitations/respond", json={"token": token, "accept": True})
    assert (r.status_code, code(r)) == (403, "csrf")
    # nothing above consumed the link
    r = accept(rv, token)
    assert r.status_code == 200 and r.json()["status"] == "accepted" and r.json()["due_at"]
    assert code(accept(rv, token)) == "invalid_token"
    row = admin.execute(
        "SELECT status::text, accepted_at IS NOT NULL, due_at > now() + interval '20 days' FROM review_assignments WHERE id = %s",
        (aid,),
    ).fetchone()
    assert row == ("accepted", True, True)  # 21 days by default
    assert state_of(admin, ms) == "IN_REVIEW"  # nobody else pending and one confirmed


def test_hand_over_to_review_waits_for_two_when_two_are_pending(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    a, b = make_reviewer(app, admin), make_reviewer(app, admin)
    ta, tb = invite(admin, editor, ms, a)[1], invite(admin, editor, ms, b)[1]
    assert accept(a, ta).status_code == 200
    assert state_of(admin, ms) == "REVIEWERS_INVITED"  # one confirmed, one still pending
    assert accept(b, tb).status_code == 200
    assert state_of(admin, ms) == "IN_REVIEW"
    roles = [
        r[0]
        for r in admin.execute(
            "SELECT actor_role FROM timeline_events WHERE manuscript_id = %s AND to_state = 'IN_REVIEW'", (ms,)
        )
    ]
    assert roles == ["system"]  # a mechanical hand-over, recorded as such


def test_expired_invitations_are_refused_and_swept(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    old, fresh = make_reviewer(app, admin), make_reviewer(app, admin)
    aid, tok = invite(admin, editor, ms, old)
    aid2, _ = invite(admin, editor, ms, fresh)
    admin.execute("UPDATE review_assignments SET invite_expires_at = now() - interval '1 minute' WHERE id = %s", (aid,))
    assert code(accept(old, tok)) == "invalid_token"
    assert code(anon(app).post("/api/v1/reviews/invitations/preview", json={"token": tok})) == "invalid_token"
    # any later review action sweeps it
    assert (
        editor.post(f"/manuscripts/{ms}/invitations/{aid2}/cancel", json={"reason": "changed my mind"}).status_code
        == 200
    )
    assert admin.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0] == "expired"
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%expired%%'", (editor.id,)
        ).fetchone()[0]
        == 1
    )


def test_racing_accept_and_decline_have_one_winner(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv = make_reviewer(app, admin)
    aid, token = invite(admin, editor, ms, rv)

    def go(i: int) -> int:
        c = TestClient(app, client=("127.0.0.1", 44000 + i), raise_server_exceptions=False)  # type: ignore[arg-type]
        c.cookies.set("jeted_session", rv.c.cookies.get("jeted_session"))
        return c.post(
            "/api/v1/reviews/invitations/respond", json={"token": token, "accept": i % 2 == 0}, headers=rv.h
        ).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(go, range(8)))
    assert sorted(codes) == [200] + [400] * 7, codes
    assert admin.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0] in (
        "accepted",
        "declined",
    )


# ------------------------------------------------------------------ the reviewer's portal and files
def test_reviewer_portal_files_and_access_windows(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv = make_reviewer(app, admin)
    aid, token = invite(admin, editor, ms, rv)
    lst = rv.get("/reviews/assignments").json()["items"]
    assert [i["id"] for i in lst] == [aid] and lst[0]["status"] == "invited"
    d = rv.get(f"/reviews/{aid}").json()
    assert d["files"] == [] and d["abstract"]  # an open invitation shows the abstract but no file
    # an unanswered invitation cannot download anything, even with a known file id
    fid = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'", (ms,)
    ).fetchone()[0]
    assert rv.get(f"/reviews/{aid}/files/{fid}/download").status_code == 404
    assert accept(rv, token).status_code == 200
    d = rv.get(f"/reviews/{aid}").json()
    assert [f["id"] for f in d["files"]] == [str(fid)]
    r = rv.get(f"/reviews/{aid}/files/{fid}/download")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "attachment" in r.headers["content-disposition"]
    audited = admin.execute(
        "SELECT actor_role, detail::text FROM audit_events WHERE action = 'file.download' AND entity = %s",
        (f"file:{fid}",),
    ).fetchall()
    assert audited and audited[0][0] == "reviewer"
    # the ORIGINAL manuscript file is not reachable through any reviewer route
    orig = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'manuscript'", (ms,)
    ).fetchone()[0]
    assert rv.get(f"/reviews/{aid}/files/{orig}/download").status_code == 404
    assert rv.get(f"/manuscripts/{ms}/files/{orig}/download").status_code == 403
    # another reviewer's assignment does not exist for me
    other = make_reviewer(app, admin)
    assert other.get(f"/reviews/{aid}").status_code == 404
    assert other.get(f"/reviews/{aid}/files/{fid}/download").status_code == 404
    # withdrawing the review request closes the door at once
    assert (
        editor.post(
            f"/manuscripts/{ms}/invitations/{aid}/cancel", json={"reason": "Replaced by another reviewer"}
        ).status_code
        == 200
    )
    assert rv.get(f"/reviews/{aid}/files/{fid}/download").status_code == 404
    assert rv.get(f"/reviews/{aid}").json()["files"] == []
    assert (
        code(editor.post(f"/manuscripts/{ms}/invitations/{aid}/cancel", json={"reason": "again please"})) == "not_open"
    )


# ------------------------------------------------------------------ reports
def test_report_validation_and_roles(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor = assigned(app, admin, author, eic)
    rv, rv2 = make_reviewer(app, admin), make_reviewer(app, admin)
    aid, tok = invite(admin, editor, ms, rv)
    _, tok2 = invite(admin, editor, ms, rv2)
    assert code(rv.post(f"/reviews/{aid}/report", json=good_report())) == "not_accepted"  # must accept first
    assert accept(rv, tok).status_code == 200
    bad: list[dict[str, Any]] = [
        good_report(scores={"originality": 4, "methodology": 3, "significance": 4}),  # missing a score
        good_report(scores={"originality": 6, "methodology": 3, "significance": 4, "clarity": 5}),
        good_report(scores={"originality": 0, "methodology": 3, "significance": 4, "clarity": 5}),
        good_report(scores={"originality": 4, "methodology": 3, "significance": 4, "clarity": 5, "extra": 1}),
        good_report(comments_to_author="too short"),
        good_report(recommendation="desk_reject"),
        good_report(recommendation="maybe"),
        {k: v for k, v in good_report().items() if k != "recommendation"},
    ]
    for b in bad:
        assert rv.post(f"/reviews/{aid}/report", json=b).status_code == 422, b
    assert editor.post(f"/reviews/{aid}/report", json=good_report()).status_code == 403
    assert rv2.post(f"/reviews/{aid}/report", json=good_report()).status_code == 404  # someone else's assignment
    assert admin.execute("SELECT count(*) FROM review_reports WHERE assignment_id = %s", (aid,)).fetchone()[0] == 0
    assert state_of(admin, ms) == "REVIEWERS_INVITED"  # the co-reviewer has not answered yet ...
    assert (
        rv.post(f"/reviews/{aid}/report", json=good_report()).status_code == 201
    )  # ... and that must not block a ready report
    assert state_of(admin, ms) == "REVIEWERS_INVITED"
    assert (
        anon(app, 46001).post("/api/v1/reviews/invitations/respond", json={"token": tok2, "accept": False}).status_code
        == 200
    )
    assert (
        state_of(admin, ms) == "DECISION_PENDING"
    )  # the last pending invitation declined: the hand-over chains in one step


def test_reports_close_the_review_and_hand_over_to_the_editor(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=2)
    (a, aid_a), (b, aid_b) = revs
    r = a.post(f"/reviews/{aid_a}/report", json=good_report())
    assert r.status_code == 201
    assert state_of(admin, ms) == "IN_REVIEW"  # one report still to come
    assert code(a.post(f"/reviews/{aid_a}/report", json=good_report())) == "already_submitted"
    assert (
        b.post(
            f"/reviews/{aid_b}/report", json=good_report(recommendation="major", comments_to_editor=None)
        ).status_code
        == 201
    )
    assert state_of(admin, ms) == "DECISION_PENDING"
    assert (
        admin.execute(
            "SELECT actor_role FROM timeline_events WHERE manuscript_id = %s AND to_state = 'DECISION_PENDING'", (ms,)
        ).fetchone()[0]
        == "system"
    )
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%reports for%%are in%%'",
            (editor.id,),
        ).fetchone()[0]
        == 1
    )
    # reports are immutable records, the audit text carries no scores or comments
    with pytest.raises(psycopg.Error):
        admin.execute("UPDATE review_reports SET comments_to_author = 'edited afterwards, ' || comments_to_author")
    dump = " ".join(r[0] for r in admin.execute("SELECT detail::text FROM audit_events WHERE action = 'review.submit'"))
    assert "CONFIDENTIAL" not in dump and "robustness" not in dump
    # the editor reads everything, with names and the confidential note
    got = editor.get(f"/manuscripts/{ms}/reviews").json()["items"]
    by = {i["assignment_id"]: i for i in got}
    assert by[aid_a]["report"]["comments_to_editor"].startswith("CONFIDENTIAL") and by[aid_a]["reviewer"]["name"]
    assert by[aid_b]["report"]["recommendation"] == "major" and by[aid_b]["report"]["comments_to_editor"] is None
    # a late report after the hand-over is refused
    assert a.get(f"/reviews/{aid_a}").json()["report"]["scores"]["clarity"] == 5
    assert code(b.post(f"/reviews/{aid_b}/report", json=good_report())) == "already_submitted"


def test_concurrent_report_submissions_have_one_winner(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, _editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid = revs[0]

    def go(i: int) -> int:
        c = TestClient(app, client=("127.0.0.1", 45000 + i), raise_server_exceptions=False)  # type: ignore[arg-type]
        c.cookies.set("jeted_session", rv.c.cookies.get("jeted_session"))
        return c.post(f"/api/v1/reviews/{aid}/report", json=good_report(), headers=rv.h).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(go, range(8)))
    assert sorted(codes) == [201] + [409] * 7, codes
    assert admin.execute("SELECT count(*) FROM review_reports WHERE assignment_id = %s", (aid,)).fetchone()[0] == 1
    assert state_of(admin, ms) == "DECISION_PENDING"
    assert (
        admin.execute(
            "SELECT count(*) FROM timeline_events WHERE manuscript_id = %s AND to_state = 'DECISION_PENDING'", (ms,)
        ).fetchone()[0]
        == 1
    )


def test_editor_moving_on_early_closes_open_reviews(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=2)
    (a, aid_a), (b, aid_b) = revs
    assert a.post(f"/reviews/{aid_a}/report", json=good_report()).status_code == 201
    pending = make_reviewer(app, admin)
    _, ptok = invite(admin, editor, ms, pending)
    assert editor.post(f"/manuscripts/{ms}/to-decision").status_code == 200
    rows = dict(
        admin.execute(
            "SELECT id::text, status::text FROM review_assignments WHERE manuscript_id = %s", (ms,)
        ).fetchall()
    )
    assert rows[aid_a] == "submitted" and rows[aid_b] == "cancelled" and "invited" not in rows.values()
    assert code(b.post(f"/reviews/{aid_b}/report", json=good_report())) == "not_open"
    assert code(accept(pending, ptok)) == "invalid_token"  # the link died with the review
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'review.cancel' AND actor_role = 'system'"
        ).fetchone()[0]
        >= 2
    )


def test_withdrawal_closes_reviews(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, _editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid = revs[0]
    fid = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'", (ms,)
    ).fetchone()[0]
    assert rv.get(f"/reviews/{aid}/files/{fid}/download").status_code == 200
    assert author.post(f"/manuscripts/{ms}/withdraw", json={"reason": "Submitted elsewhere"}).status_code == 200
    assert rv.get(f"/reviews/{aid}/files/{fid}/download").status_code == 404
    assert code(rv.post(f"/reviews/{aid}/report", json=good_report())) == "not_open"


# ------------------------------------------------------------------ cancelling, assignment of editors, rounds
def test_cancelling_the_last_pending_invitation_lets_the_review_start(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    a, b = make_reviewer(app, admin), make_reviewer(app, admin)
    ta = invite(admin, editor, ms, a)[1]
    bid, _ = invite(admin, editor, ms, b)
    assert accept(a, ta).status_code == 200 and state_of(admin, ms) == "REVIEWERS_INVITED"
    assert (
        editor.post(f"/manuscripts/{ms}/invitations/{bid}/cancel", json={"reason": "No longer needed"}).status_code
        == 200
    )
    assert state_of(admin, ms) == "IN_REVIEW"  # nobody pending any more and one confirmed
    assert author.post(f"/manuscripts/{ms}/invitations/{bid}/cancel", json={"reason": "mine"}).status_code == 403
    assert editor.post(f"/manuscripts/{ms}/invitations/{bid}/cancel", json={"reason": "x"}).status_code == 422


def test_a_reviewer_cannot_become_the_handling_editor(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    both = make_reviewer(app, admin)
    admin.execute(
        "INSERT INTO journal_roles (user_id, journal_id, role) SELECT %s, journal_id, 'editor' FROM journal_roles WHERE user_id = %s LIMIT 1",
        (both.id, both.id),
    )
    invite(admin, editor, ms, both)
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(both.id)})
    assert (r.status_code, code(r)) == (409, "conflict_of_interest") and "is a reviewer of this manuscript" in r.json()[
        "reasons"
    ]


def test_second_round_with_the_same_reviewer(app: object, admin: psycopg.Connection, author: Actor, eic: Actor) -> None:
    ms, editor, revs = in_review(app, admin, author, eic, n=1)
    rv, aid1 = revs[0]
    assert rv.post(f"/reviews/{aid1}/report", json=good_report(recommendation="major")).status_code == 201
    assert state_of(admin, ms) == "DECISION_PENDING"
    assert editor.post(f"/manuscripts/{ms}/decision", json={"type": "major", "letter": LETTER}).status_code == 200
    assert author.upload(ms, make_docx(body="Revised text for round two.")).status_code == 201
    r = author.post(
        f"/manuscripts/{ms}/revision", json={"response": "We have addressed each point in the revised manuscript."}
    )
    assert r.status_code == 200 and state_of(admin, ms) == "REVISION_SUBMITTED"
    aid2, tok2 = invite(admin, editor, ms, rv)  # the same person may review the revision
    assert aid2 != aid1 and state_of(admin, ms) == "REVIEWERS_INVITED"
    assert (
        admin.execute(
            "SELECT actor_role FROM timeline_events WHERE manuscript_id = %s AND to_state = 'REVIEWERS_INVITED' ORDER BY id DESC LIMIT 1",
            (ms,),
        ).fetchone()[0]
        == "editor"
    )
    assert accept(rv, tok2).status_code == 200 and state_of(admin, ms) == "IN_REVIEW"
    assert rv.post(f"/reviews/{aid2}/report", json=good_report(recommendation="accept")).status_code == 201
    assert state_of(admin, ms) == "DECISION_PENDING"
    items = editor.get(f"/manuscripts/{ms}/reviews").json()["items"]
    assert [(i["round"], i["status"]) for i in items] == [(1, "submitted"), (2, "submitted")]
    assert len(rv.get("/reviews/assignments").json()["items"]) == 2
    # the round-1 report is untouched and the reviewer still sees both versions' anonymised copies
    assert len(rv.get(f"/reviews/{aid2}").json()["files"]) == 2


# ------------------------------------------------------------------ deadlines
def test_review_deadlines_are_staff_only_and_extendable(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor
) -> None:
    ms, editor = assigned(app, admin, author, eic)
    a, b = make_reviewer(app, admin), make_reviewer(app, admin)
    ta = invite(admin, editor, ms, a)[1]
    invite(admin, editor, ms, b)
    assert accept(a, ta).status_code == 200
    keys = [i["key"] for i in editor.get(f"/manuscripts/{ms}/deadlines").json()["items"]]
    inv_key = next(k for k in keys if k.startswith("invite:"))
    rev_key = next(k for k in keys if k.startswith("review:"))
    assert author.get(f"/manuscripts/{ms}/deadlines").json()["items"] == []  # the author sees no reviewer timings
    r = editor.post(f"/manuscripts/{ms}/deadlines/{inv_key}/extension", json={"days": 3, "reason": "Away this week"})
    assert (r.status_code, code(r)) == (409, "not_extendable")
    before = a.get("/reviews/assignments").json()["items"][0]["due_at"]
    assert (
        editor.post(
            f"/manuscripts/{ms}/deadlines/{rev_key}/extension", json={"days": 7, "reason": "Reviewer asked for a week"}
        ).status_code
        == 201
    )
    after = a.get("/reviews/assignments").json()["items"][0]["due_at"]
    assert datetime.fromisoformat(after) - datetime.fromisoformat(before) == timedelta(days=7)
