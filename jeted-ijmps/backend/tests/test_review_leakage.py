"""B4 exit criterion: THE LEAKAGE SUITE, over HTTP.

One manuscript with two completed reviews is seeded with unique "canary" strings (author name/institution/funding, reviewer
names/emails/ids, review comments, confidential notes). Then EVERY readable endpoint — and the e-mails and notifications that were
queued — is crawled as EVERY role, before and after the editor's decision, and each response is searched for canaries the role must
never see. Positive controls prove the crawl is not vacuous (the people who may see a canary do see it).

Rules under test (double-blind):
* reviewers never learn who the authors are, nor who the other reviewers are, nor what they wrote; they cannot reach originals;
* authors never learn who reviewed, nor scores/recommendations/confidential notes; reviewers' comments reach them only
  after the editor has decided, anonymised as "Reviewer N";
* office, production, integrity and admin never see reviewer identities, comments or notes (admin: no manuscript content at all).
"""

from __future__ import annotations

import io
import re
import uuid
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest

from tests.docfiles import make_docx
from tests.reviewhelpers import (  # noqa: F401  (fixtures)
    LETTER,
    _scanner_up,
    accept,
    app,
    author,
    eic,
    good_report,
    invite,
    make_reviewer,
    scanner,
    state_of,
    storage,
    submit_new,
)
from tests.subhelpers import Actor

AUTHOR_NAME = "Canary Authorname"
AUTHOR_INST = "Canary Institute of Leakage"
FUNDING = "CANARY-FUNDING-GRANT-7788"
R1_NAME, R2_NAME = "Rowan Reviewerson", "Sasha Secondreviewer"
R1_INST, R2_INST = "Reviewer Canary College", "Second Canary Polytechnic"
C1, C2 = (
    "AUTHOR-COMMENT-R1 the sampling frame needs a clearer description.",
    "AUTHOR-COMMENT-R2 please add the robustness table.",
)
N1, N2 = "EDITOR-NOTE-R1-SECRET", "EDITOR-NOTE-R2-SECRET"


@dataclass
class World:
    db: psycopg.Connection
    ms: str
    author: Actor
    editor: Actor
    eic: Actor
    r1: Actor
    r2: Actor
    a1: str
    a2: str
    copy_id: str
    orig_id: str


@pytest.fixture(scope="module")
def world(app: object, db_url: str) -> Iterator[World]:
    db = psycopg.connect(db_url, autocommit=True)
    author, eic = Actor(app, db, "author"), Actor(app, db, "eic")
    db.execute("UPDATE users SET name = 'Canary Submittername' WHERE id = %s", (author.id,))
    ms = submit_new(author, docx=make_docx(author=AUTHOR_NAME, company=AUTHOR_INST))
    db.execute(
        "UPDATE manuscript_authors SET name = %s, affiliation = %s WHERE manuscript_id = %s",
        (AUTHOR_NAME, AUTHOR_INST, ms),
    )
    db.execute("UPDATE manuscripts SET funding = %s WHERE id = %s", (FUNDING, ms))
    assert eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True}).status_code == 200
    editor = Actor(app, db, "editor")
    assert eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(editor.id)}).status_code == 200
    r1 = make_reviewer(app, db, name=R1_NAME, affiliation=R1_INST)
    r2 = make_reviewer(app, db, name=R2_NAME, affiliation=R2_INST)
    ids = []
    for rv in (r1, r2):
        aid, tok = invite(db, editor, ms, rv)
        assert accept(rv, tok).status_code == 200
        ids.append(aid)
    assert state_of(db, ms) == "IN_REVIEW"
    assert (
        r1.post(f"/reviews/{ids[0]}/report", json=good_report(comments_to_author=C1, comments_to_editor=N1)).status_code
        == 201
    )
    assert (
        r2.post(
            f"/reviews/{ids[1]}/report",
            json=good_report(comments_to_author=C2, comments_to_editor=N2, recommendation="major"),
        ).status_code
        == 201
    )
    assert state_of(db, ms) == "DECISION_PENDING"
    copy_id = str(
        db.execute(
            "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'", (ms,)
        ).fetchone()[0]
    )  # type: ignore[index]
    orig_id = str(
        db.execute(
            "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'manuscript'", (ms,)
        ).fetchone()[0]
    )  # type: ignore[index]
    yield World(db, ms, author, editor, eic, r1, r2, ids[0], ids[1], copy_id, orig_id)
    db.close()


# ------------------------------------------------------------------ the crawler
def body_text(r: Any) -> str:
    raw: bytes = r.content
    if raw[:2] == b"PK":  # a DOCX: search every part of the archive, not just the compressed bytes
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                return "\n".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist())
        except zipfile.BadZipFile:
            pass
    return raw.decode("utf-8", "ignore")


def urls(w: World) -> list[str]:
    return [
        "/me",
        "/manuscripts",
        f"/manuscripts/{w.ms}",
        f"/manuscripts/{w.ms}/deadlines",
        f"/manuscripts/{w.ms}/messages",
        f"/manuscripts/{w.ms}/reviews",
        f"/manuscripts/{w.ms}/reviewer-suggestions",
        f"/manuscripts/{w.ms}/files/{w.orig_id}/download",
        f"/manuscripts/{w.ms}/files/{w.copy_id}/download",
        "/reviews/assignments",
        f"/reviews/{w.a1}",
        f"/reviews/{w.a2}",
        f"/reviews/{w.a1}/files/{w.copy_id}/download",
        f"/reviews/{w.a2}/files/{w.copy_id}/download",
        f"/reviews/{w.a1}/files/{w.orig_id}/download",
        "/admin/audit?limit=200",
    ]


def crawl(actor: Actor, w: World) -> tuple[str, int]:
    """(everything the actor can read from any endpoint, number of 200 responses)."""
    chunks, ok = [], 0
    for u in urls(w):
        r = actor.get(u)
        assert r.status_code < 500, (u, r.status_code, r.text[:200])
        ok += r.status_code == 200
        chunks.append(f"### {u} {r.status_code}\n{body_text(r)}")
    return "\n".join(chunks), ok


def inbox(w: World, user: uuid.UUID) -> str:
    rows = w.db.execute("SELECT subject, body FROM email_outbox WHERE to_user_id = %s", (user,)).fetchall()
    notes = w.db.execute("SELECT text FROM notifications WHERE user_id = %s", (user,)).fetchall()
    return "\n".join([*(" ".join(r) for r in rows), *(n[0] for n in notes)])


def uid_strings(*actors: Actor) -> list[str]:
    return [str(a.id) for a in actors] + [a.email for a in actors]


def leaks(text: str, forbidden: list[str]) -> list[str]:
    low = text.lower()
    return [f for f in forbidden if f.lower() in low]


def reviewer_secrets(w: World) -> list[str]:
    return [R1_NAME, R2_NAME, R1_INST, R2_INST, *uid_strings(w.r1, w.r2), N1, N2]


def author_secrets(w: World) -> list[str]:
    return [AUTHOR_NAME, AUTHOR_INST, FUNDING, "Canary Submittername", *uid_strings(w.author)]


def make_actor(app: object, w: World, role: str) -> Actor:
    return Actor(app, w.db, role)


# ------------------------------------------------------------------ before the decision
def test_author_sees_no_reviewer_identity_and_no_comments_before_the_decision(world: World) -> None:
    text, ok = crawl(world.author, world)
    assert ok >= 4  # the author really could read their manuscript, deadlines, messages ... (non-vacuous)
    assert (
        leaks(text, reviewer_secrets(world) + [C1, C2, "methodology", "significance", "clarity", "recommendation"])
        == []
    )
    d = world.author.get(f"/manuscripts/{world.ms}").json()
    assert d["review_progress"] == {
        "reviewers_confirmed": 2,
        "invitations_pending": 0,
        "reports_received": 2,
    }  # counts, nothing else
    assert d["reviewer_comments"] == [] and "authors" in d
    assert world.author.get(f"/manuscripts/{world.ms}/reviews").status_code == 403
    assert world.author.get(f"/reviews/{world.a1}").status_code == 403
    assert leaks(inbox(world, world.author.id), reviewer_secrets(world) + [C1, C2]) == []


def test_reviewers_never_learn_the_authors_or_each_other(world: World) -> None:
    for me, other, my_aid, other_aid in (
        (world.r1, world.r2, world.a1, world.a2),
        (world.r2, world.r1, world.a2, world.a1),
    ):
        text, ok = crawl(me, world)
        assert ok >= 4  # list, own assignment, anonymised copy ... (non-vacuous)
        other_secrets = uid_strings(other) + [
            R1_NAME if other is world.r1 else R2_NAME,
            R1_INST if other is world.r1 else R2_INST,
            C1 if other is world.r1 else C2,
            N1 if other is world.r1 else N2,
        ]
        assert leaks(text, author_secrets(world) + other_secrets + uid_strings(world.editor, world.eic)) == []
        assert (
            me.get(f"/reviews/{other_aid}").status_code,
            me.post(f"/reviews/{other_aid}/report", json=good_report()).status_code,
        ) == (404, 404)
        assert (
            me.get(f"/reviews/{my_aid}/files/{world.orig_id}/download").status_code == 404
        )  # the original is never reviewer-visible
        for path in (
            f"/manuscripts/{world.ms}",
            f"/manuscripts/{world.ms}/files/{world.orig_id}/download",
            f"/manuscripts/{world.ms}/reviews",
            f"/manuscripts/{world.ms}/messages",
        ):
            assert me.get(path).status_code in (403, 404), path
        assert leaks(inbox(world, me.id), author_secrets(world) + other_secrets) == []
    # positive control: a reviewer does read the abstract, the anonymised copy and their own report
    mine, _ = crawl(world.r1, world)
    assert "Digital adoption" in mine and C1 in mine and N1 in mine and "<w:t>" in mine


def test_the_anonymised_copy_carries_no_author_metadata(world: World) -> None:
    r = world.r1.get(f"/reviews/{world.a1}/files/{world.copy_id}/download")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert leaks(body_text(r), [AUTHOR_NAME, AUTHOR_INST, "Canary"]) == []
    orig = world.author.get(f"/manuscripts/{world.ms}/files/{world.orig_id}/download")
    assert AUTHOR_NAME in body_text(
        orig
    )  # the author's own original still carries it, so the check above means something


@pytest.mark.parametrize("role", ["office", "production", "integrity", "admin"])
def test_other_staff_never_see_reviewers_or_review_content(app: object, world: World, role: str) -> None:
    who = make_actor(app, world, role)
    text, _ = crawl(who, world)
    assert leaks(text, reviewer_secrets(world) + [C1, C2]) == [], role
    if role in ("office", "production", "integrity", "admin"):
        assert leaks(text, [AUTHOR_NAME, AUTHOR_INST, FUNDING]) == [], role  # nor do they gain the authors' identity
    if role == "admin":
        assert (
            leaks(text, ["Digital adoption", "methodology", "significance"]) == []
        )  # no manuscript content for the platform administrator
    assert who.get(f"/manuscripts/{world.ms}/reviews").status_code in (403, 404)


def test_staff_with_identity_rights_do_see_everything(world: World) -> None:
    """Positive control: the crawl does find the canaries where they are allowed."""
    for who in (world.editor, world.eic):
        text, ok = crawl(who, world)
        assert ok >= 6
        for must in (R1_NAME, R2_NAME, R1_INST, N1, N2, C1, C2, AUTHOR_NAME, AUTHOR_INST):
            assert must in text, (who is world.editor, must)
    items = world.editor.get(f"/manuscripts/{world.ms}/reviews").json()["items"]
    assert {i["reviewer"]["name"] for i in items} == {R1_NAME, R2_NAME}


def test_audit_view_masks_reviewer_identity_for_those_without_the_right(app: object, world: World) -> None:
    """The audit log must not let the administrator or integrity officer map a reviewer to a manuscript."""
    rows = world.db.execute(
        "SELECT count(*) FROM audit_events WHERE actor_role = 'reviewer' AND actor_id IS NOT NULL"
    ).fetchone()[0]  # type: ignore[index]
    assert rows >= 4  # the database does record who acted (accept, report, download ...)
    for role in ("admin", "integrity"):
        who = make_actor(app, world, role)
        entries = who.get("/admin/audit?limit=200").json()["entries"]
        reviewer_rows = [e for e in entries if e["actor_role"] == "reviewer"]
        assert reviewer_rows and all(e["actor_id"] is None for e in reviewer_rows), role
        assert leaks(str(entries), uid_strings(world.r1, world.r2)) == [], role
    entries = world.eic.get("/admin/audit?limit=200").json()["entries"]  # the EiC may know
    assert {e["actor_id"] for e in entries if e["actor_role"] == "reviewer"} >= {str(world.r1.id), str(world.r2.id)}


def test_an_unrelated_reviewer_and_an_unrelated_author_see_nothing(app: object, world: World) -> None:
    for role in ("reviewer", "author", "editor"):
        who = make_actor(app, world, role)
        text, _ = crawl(who, world)
        assert leaks(text, reviewer_secrets(world) + author_secrets(world) + [C1, C2, "Digital adoption"]) == [], role


# ------------------------------------------------------------------ after the decision
def test_after_the_decision_the_author_gets_anonymised_comments_only(world: World) -> None:
    r = world.editor.post(f"/manuscripts/{world.ms}/decision", json={"type": "minor", "letter": LETTER})
    assert r.status_code == 200
    text, ok = crawl(world.author, world)
    assert ok >= 4
    d = world.author.get(f"/manuscripts/{world.ms}").json()
    comments = d["reviewer_comments"]
    assert sorted(c["label"] for c in comments) == ["Reviewer 1", "Reviewer 2"]
    assert {c["comments"] for c in comments} == {C1, C2}
    assert all(set(c) == {"round", "label", "comments"} for c in comments)  # nothing else rides along
    # the comments are now visible; identities, notes, scores and recommendations are still not
    assert leaks(text, reviewer_secrets(world) + ["methodology", "significance", "clarity", '"recommendation"']) == []
    assert leaks(inbox(world, world.author.id), reviewer_secrets(world)) == []
    # the reviewers lose nothing they were entitled to, and still learn nothing new
    for rv in (world.r1, world.r2):
        t, _ = crawl(rv, world)
        assert leaks(t, author_secrets(world)) == []
    # an author who is not the submitter still sees nothing
    stranger = Actor(world_app(world), world.db, "author")
    assert leaks(crawl(stranger, world)[0], [C1, C2, R1_NAME, "Digital adoption"]) == []


def world_app(w: World) -> object:
    return w.author.c.app


def test_nothing_but_the_reviewer_copy_is_ever_reviewer_visible(world: World) -> None:
    rows = world.db.execute(
        "SELECT kind::text, reviewer_visible FROM manuscript_files WHERE manuscript_id = %s ORDER BY kind", (world.ms,)
    ).fetchall()
    assert {k for k, v in rows if v} == {"reviewer_copy"}
    assert re.fullmatch(r"[0-9a-f-]{36}", world.copy_id)
