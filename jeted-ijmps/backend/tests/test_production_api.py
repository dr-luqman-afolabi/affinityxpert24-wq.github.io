"""B6: production steps, galleys, proof approval, publication (manual and automatic), issues, DOI settings, deadlines."""

from __future__ import annotations

import psycopg
import pytest

from tests.docfiles import make_docx, make_pdf
from tests.prodhelpers import (
    GOOD_PUB,
    JATS,
    approve,
    galley,
    new_issue,
    published_article,
    reset_publication,
    send_proofs,
    to_production,
)
from tests.reviewhelpers import app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor, state_of


@pytest.fixture(autouse=True)
def _clean(admin: psycopg.Connection) -> None:
    reset_publication(admin)


def production_staff(app: object, admin: psycopg.Connection) -> Actor:
    return Actor(app, admin, "production")


# ------------------------------------------------------------------ the whole road
def test_accepted_to_published_by_hand_when_automation_is_off(app, admin, author, eic) -> None:
    reset_publication(admin, auto_publish=False)
    issue = new_issue(eic)
    ms, editor = to_production(app, admin, author, eic)
    fid = send_proofs(editor, ms)
    assert state_of(admin, ms) == "PROOFING"
    r = approve(author, ms, fid)
    assert (
        r.status_code == 200 and r.json()["state"] == "PROOFING" and r.json()["published"] is False
    )  # policy says: a person publishes
    assert editor.post(f"/manuscripts/{ms}/production/schedule").status_code == 200
    assert state_of(admin, ms) == "SCHEDULED"
    assert (
        editor.post(f"/manuscripts/{ms}/publish", json={"issue_id": issue}).status_code == 403
    )  # only the Editor-in-Chief publishes
    r = eic.post(f"/manuscripts/{ms}/publish", json={"issue_id": issue})
    assert r.status_code == 200, r.text
    assert state_of(admin, ms) == "PUBLISHED" and r.json()["article_no"] == 1
    actors = [
        x[0]
        for x in admin.execute("SELECT actor_role FROM timeline_events WHERE manuscript_id = %s ORDER BY id", (ms,))
    ]
    assert actors[-1] == "eic" and "system" not in actors[-3:]


def test_automatic_policy_publishes_after_the_author_approves(app, admin, author, eic) -> None:
    new_issue(eic)
    ms, _art = published_article(app, admin, author, eic)
    assert state_of(admin, ms) == "PUBLISHED"
    tl = admin.execute(
        "SELECT to_state::text, actor_role FROM timeline_events WHERE manuscript_id = %s ORDER BY id DESC LIMIT 2",
        (ms,),
    ).fetchall()
    assert tl == [("PUBLISHED", "system"), ("SCHEDULED", "system")]
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'article.publish' AND detail->>'automatic' = 'true'"
        ).fetchone()[0]
        >= 1
    )
    assert admin.execute(
        "SELECT 1 FROM email_outbox WHERE template = 'published' AND to_user_id = %s", (author.id,)
    ).fetchone()


def test_without_an_open_issue_nothing_is_published_until_one_exists(app, admin, author, eic) -> None:
    ms, editor = to_production(app, admin, author, eic)
    fid = send_proofs(editor, ms)
    assert approve(author, ms, fid).json()["state"] == "PROOFING"
    assert admin.execute("SELECT count(*) FROM articles").fetchone()[0] == 0
    r = eic.post("/issues", json={"volume": 2, "number": 1, "year": 2027})
    assert r.status_code == 201 and r.json()["auto_published"] == 1
    assert state_of(admin, ms) == "PUBLISHED"


def test_automation_switched_off_publishes_nothing(app, admin, author, eic) -> None:
    reset_publication(admin, auto_publish=False)
    new_issue(eic)
    ms, editor = to_production(app, admin, author, eic)
    approve(author, ms, send_proofs(editor, ms))
    assert state_of(admin, ms) == "PROOFING"


def test_an_open_integrity_case_blocks_automatic_and_manual_publication(app, admin, author, eic) -> None:
    issue = new_issue(eic)
    ms, editor = to_production(app, admin, author, eic)
    admin.execute(
        "INSERT INTO integrity_cases (manuscript_id, source, summary) VALUES (%s, 'test', 'possible duplicate publication')",
        (ms,),
    )
    approve(author, ms, send_proofs(editor, ms))
    assert state_of(admin, ms) == "PROOFING"  # the system did not publish
    assert editor.post(f"/manuscripts/{ms}/production/schedule").status_code == 200
    r = eic.post(f"/manuscripts/{ms}/publish", json={"issue_id": issue})
    assert r.status_code == 409 and r.json()["code"] == "integrity_case_open"
    admin.execute("UPDATE integrity_cases SET status = 'closed' WHERE manuscript_id = %s", (ms,))
    assert eic.post(f"/manuscripts/{ms}/publish", json={"issue_id": issue}).status_code == 200


# ------------------------------------------------------------------ the author approves one exact file
def test_approval_is_of_one_file_and_a_newer_galley_voids_it(app, admin, author, eic) -> None:
    reset_publication(admin, auto_publish=False)
    new_issue(eic)
    ms, editor = to_production(app, admin, author, eic)
    first = send_proofs(editor, ms)
    assert approve(author, ms, first).status_code == 200
    second = galley(editor, ms, make_pdf(body_marker="corrected")).json()[
        "id"
    ]  # production corrects the typesetting afterwards
    assert (
        editor.post(f"/manuscripts/{ms}/production/schedule").json()["code"] == "stale_proofs"
    )  # the approved file is no longer the newest
    r = editor.post(f"/manuscripts/{ms}/production/proof")  # proofs re-sent: the earlier approval is void
    assert r.status_code == 200
    assert (
        admin.execute(
            "SELECT approved_at, proofs_file_id FROM production_records WHERE manuscript_id = %s", (ms,)
        ).fetchone()[0]
        is None
    )
    assert approve(author, ms, first).json()["code"] == "stale_proofs"
    assert approve(author, ms, second).status_code == 200


def test_only_the_submitting_author_may_approve_and_only_in_proofing(app, admin, author, eic) -> None:
    ms, editor = to_production(app, admin, author, eic)
    stranger = Actor(app, admin, "author")
    assert approve(author, ms, "00000000-0000-0000-0000-000000000000").status_code == 409  # not in proofing yet
    fid = send_proofs(editor, ms)
    assert approve(stranger, ms, fid).status_code == 404
    assert approve(editor, ms, fid).status_code == 403
    assert approve(eic, ms, fid).status_code == 403


def test_schedule_needs_the_authors_approval(app, admin, author, eic) -> None:
    reset_publication(admin, auto_publish=False)
    ms, editor = to_production(app, admin, author, eic)
    send_proofs(editor, ms)
    r = editor.post(f"/manuscripts/{ms}/production/schedule")
    assert r.status_code == 409 and r.json()["code"] == "proofs_not_approved"


# ------------------------------------------------------------------ galleys
def test_galley_rules(app, admin, author, eic, scanner) -> None:
    ms, editor = to_production(app, admin, author, eic)
    assert galley(editor, ms, make_docx(), name="paper.docx").status_code == 422  # not a PDF
    assert galley(editor, ms, b"%PDF-not really", name="x.pdf").status_code == 422
    assert galley(author, ms).status_code == 403  # authors never upload galleys
    assert (
        author.upload(ms, make_pdf(), "a.pdf", kind="galley_pdf").status_code == 422
    )  # nor through their own endpoint
    assert editor.post(f"/manuscripts/{ms}/production/proof").json()["code"] == "galley_required"
    scanner.down = True
    r = galley(editor, ms)
    assert r.status_code == 201 and r.json()["scan"] == "pending"
    assert (
        editor.post(f"/manuscripts/{ms}/production/proof").json()["code"] == "galley_not_ready"
    )  # never send an unscanned file
    scanner.down = False


def test_xml_galley_must_be_plain_well_formed_jats(app, admin, author, eic) -> None:
    ms, editor = to_production(app, admin, author, eic)
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><article>&a;</article>'
    assert galley(editor, ms, bomb, kind="galley_xml", name="a.xml").json()["code"] == "active_content"
    assert galley(editor, ms, b"<article><unclosed></article>", kind="galley_xml", name="a.xml").status_code == 422
    assert galley(editor, ms, b"<html/>", kind="galley_xml", name="a.xml").json()["code"] == "content_mismatch"
    assert galley(editor, ms, JATS, kind="galley_xml", name="a.xml").status_code == 201


def test_galleys_only_while_in_production_or_proofing(app, admin, author, eic) -> None:
    new_issue(eic)
    ms, _ = published_article(app, admin, author, eic)
    other, editor = to_production(app, admin, author, eic)
    assert galley(eic, ms).status_code == 409  # already published: the record is frozen
    assert galley(editor, other).status_code == 201


def test_production_role_works_but_cannot_publish(app, admin, author, eic) -> None:
    reset_publication(admin, auto_publish=False)
    issue = new_issue(eic)
    ms, _editor = to_production(app, admin, author, eic)
    prod = production_staff(app, admin)
    fid = send_proofs(prod, ms)  # a production-role user (not the handling editor) can send proofs
    assert state_of(admin, ms) == "PROOFING"
    approve(author, ms, fid)
    assert prod.post(f"/manuscripts/{ms}/production/schedule").status_code == 200
    assert prod.post(f"/manuscripts/{ms}/publish", json={"issue_id": issue}).status_code == 403
    st = prod.get(f"/manuscripts/{ms}/production").json()
    assert st["state"] == "SCHEDULED" and len(st["galleys"]) == 1


def test_authors_see_only_the_proofs_they_were_asked_to_approve(app, admin, author, eic) -> None:
    ms, editor = to_production(app, admin, author, eic)
    galley(editor, ms, make_pdf(body_marker="draft one"))
    proofs = send_proofs(editor, ms)
    galley(editor, ms, make_pdf(body_marker="working copy"))  # newer, not yet sent
    seen = author.get(f"/manuscripts/{ms}/production").json()
    assert [g["id"] for g in seen["galleys"]] == [proofs] and seen["proofs_file_id"] == proofs
    assert len(editor.get(f"/manuscripts/{ms}/production").json()["galleys"]) == 3
    assert author.c.get(f"/api/v1/manuscripts/{ms}/files/{proofs}/download", headers=author.h).status_code == 200


def test_a_listed_author_cannot_run_production_on_their_own_paper(app, admin, author, eic) -> None:
    ms, editor = to_production(app, admin, author, eic)
    admin.execute("UPDATE manuscript_authors SET email = %s WHERE manuscript_id = %s", (editor.email, ms))
    assert galley(editor, ms).json()["code"] == "conflict_of_interest"


# ------------------------------------------------------------------ issues
def test_issue_rules(app, admin, author, eic) -> None:
    i1 = new_issue(eic, 3, 1)
    assert eic.post("/issues", json={"volume": 3, "number": 1, "year": 2027}).json()["code"] == "issue_exists"
    assert Actor(app, admin, "editor").post("/issues", json={"volume": 9, "number": 9, "year": 2027}).status_code == 403
    assert eic.post(f"/issues/{i1}/publish").json()["code"] == "issue_empty"
    _ms, _ = published_article(app, admin, author, eic)
    assert eic.post(f"/issues/{i1}/publish").status_code == 200
    assert eic.post(f"/issues/{i1}/publish").json()["code"] == "issue_closed"
    ms2, editor = to_production(app, admin, author, eic)
    approve(author, ms2, send_proofs(editor, ms2))
    assert state_of(admin, ms2) == "PROOFING"  # the closed issue takes nothing more; no other issue is open
    assert admin.execute("SELECT status FROM issues WHERE id = %s", (i1,)).fetchone()[0] == "published"


def test_the_earliest_open_issue_is_filled_first_and_articles_are_numbered(app, admin, author, eic) -> None:
    later = new_issue(eic, 5, 2)
    earlier = new_issue(eic, 5, 1)
    _, _a1 = published_article(app, admin, author, eic)
    _, _a2 = published_article(app, admin, author, eic)
    rows = admin.execute("SELECT issue_id::text, article_no FROM articles ORDER BY article_no").fetchall()
    assert rows == [(earlier, 1), (earlier, 2)] and later != earlier


# ------------------------------------------------------------------ DOI, Crossref
def test_settings_are_validated(app, admin, eic) -> None:
    put = lambda body: eic.put("/admin/settings/publication", json=body)
    assert put({"doi_prefix": "11.1234"}).status_code == 422
    assert put({"doi_prefix": "10.99999"}).json()["code"] == "deposit_details_missing"
    assert put({**GOOD_PUB, "issn_online": "2049-3631"}).status_code == 422  # wrong check digit
    assert put({**GOOD_PUB, "depositor_email": "not-an-address"}).status_code == 422
    assert Actor(app, admin, "editor").put("/admin/settings/publication", json=GOOD_PUB).status_code == 403
    assert put(GOOD_PUB).status_code == 200


def test_with_a_prefix_the_article_gets_a_doi_and_a_checked_deposit(app, admin, author, eic) -> None:
    from app.pubmeta import crossref

    assert eic.put("/admin/settings/publication", json=GOOD_PUB).status_code == 200
    new_issue(eic, 7, 3)
    _, art = published_article(app, admin, author, eic)
    doi = admin.execute("SELECT doi FROM articles WHERE id = %s", (art,)).fetchone()[0]
    assert doi == "10.99999/jeted.7.3.1"
    dep = admin.execute(
        "SELECT id, status, deposit_xml, xml_sha256 FROM doi_deposits WHERE article_id = %s", (art,)
    ).fetchone()
    assert dep[1] == "pending" and crossref.check_structure(dep[2]) == [] and crossref.sha256(dep[2]) == dep[3]
    assert (
        "Amina" in dep[2] and "@" not in dep[2].split("</head>")[1]
    )  # authors' e-mail addresses are not in the deposit
    r = eic.get(f"/admin/doi-deposits/{dep[0]}/xml")
    assert r.status_code == 200 and r.text == dep[2]
    assert Actor(app, admin, "author").get(f"/admin/doi-deposits/{dep[0]}/xml").status_code == 403
    assert (
        eic.put("/admin/settings/publication", json={**GOOD_PUB, "doi_prefix": "10.88888"}).json()["code"]
        == "prefix_locked"
    )


def test_without_a_prefix_the_doi_is_pending_and_can_be_assigned_later(app, admin, author, eic) -> None:
    new_issue(eic)
    _, art = published_article(app, admin, author, eic)
    assert admin.execute("SELECT doi FROM articles WHERE id = %s", (art,)).fetchone()[0] is None  # decision D2: pending
    assert admin.execute("SELECT count(*) FROM doi_deposits").fetchone()[0] == 0
    assert eic.post("/admin/doi/assign-pending").json()["code"] == "doi_prefix_not_set"
    eic.put("/admin/settings/publication", json=GOOD_PUB)
    assert eic.post("/admin/doi/assign-pending").json() == {"assigned": 1}
    assert admin.execute("SELECT doi FROM articles WHERE id = %s", (art,)).fetchone()[0].startswith("10.99999/")
    assert eic.post("/admin/doi/assign-pending").json() == {"assigned": 0}  # idempotent
    assert admin.execute("SELECT count(*) FROM doi_deposits").fetchone()[0] == 1


# ------------------------------------------------------------------ deadlines (B5 ladder covers production)
def test_production_is_a_tracked_deadline_with_its_own_clock(app, admin, author, eic) -> None:
    ms, editor = to_production(app, admin, author, eic)
    items = {i["key"]: i for i in editor.get(f"/manuscripts/{ms}/deadlines").json()["items"]}
    assert items["production"]["owner"] == "editor" and items["production"]["days"] == 14
    first = items["production"]["started_at"]
    send_proofs(editor, ms)
    again = {i["key"]: i for i in editor.get(f"/manuscripts/{ms}/deadlines").json()["items"]}
    assert again["production"]["started_at"] == first  # sending proofs does not restart the clock
    assert (
        editor.post(
            f"/manuscripts/{ms}/deadlines/production/extension", json={"days": 5, "reason": "typesetter delay"}
        ).status_code
        == 201
    )


def test_publishing_refuses_when_a_newer_galley_is_still_unscanned(app, admin, author, eic) -> None:
    """Belt and braces under the schedule check: a newer upload that is not clean yet also blocks publication."""
    reset_publication(admin, auto_publish=False)
    issue = new_issue(eic)
    ms, editor = to_production(app, admin, author, eic)
    approve(author, ms, send_proofs(editor, ms))
    assert editor.post(f"/manuscripts/{ms}/production/schedule").status_code == 200
    admin.execute(
        "INSERT INTO manuscript_files (manuscript_id, kind, version, original_name, size_bytes, sha256, storage_key, scan, uploaded_by) "
        "SELECT %s, 'galley_pdf', 99, 'late.pdf', 10, repeat('a', 64), 'late/' || gen_random_uuid(), 'pending', %s",
        (ms, editor.id),
    )
    r = eic.post(f"/manuscripts/{ms}/publish", json={"issue_id": issue})
    assert r.status_code == 409 and r.json()["code"] == "stale_proofs"
    assert state_of(admin, ms) == "SCHEDULED" and admin.execute("SELECT count(*) FROM articles").fetchone()[0] == 0


def test_publishing_into_a_closed_issue_is_refused(app, admin, author, eic) -> None:
    reset_publication(admin, auto_publish=False)
    closed = new_issue(eic, 7, 1)
    first, editor = to_production(app, admin, author, eic)
    approve(author, first, send_proofs(editor, first))
    editor.post(f"/manuscripts/{first}/production/schedule")
    assert eic.post(f"/manuscripts/{first}/publish", json={"issue_id": closed}).status_code == 200
    assert eic.post(f"/issues/{closed}/publish").status_code == 200
    second, editor2 = to_production(app, admin, author, eic)
    approve(author, second, send_proofs(editor2, second))
    editor2.post(f"/manuscripts/{second}/production/schedule")
    r = eic.post(f"/manuscripts/{second}/publish", json={"issue_id": closed})
    assert r.status_code == 409 and r.json()["code"] == "issue_closed"
    assert state_of(admin, second) == "SCHEDULED"


def test_a_user_who_is_both_author_and_editor_in_chief_cannot_approve_someone_elses_proofs(
    app, admin, author, eic
) -> None:
    ms, editor = to_production(app, admin, author, eic)
    fid = send_proofs(editor, ms)
    both = Actor(app, admin, "author", "eic")  # holds the permission, but is not the submitter
    assert approve(both, ms, fid).status_code == 404
    assert (
        admin.execute("SELECT approved_at FROM production_records WHERE manuscript_id = %s", (ms,)).fetchone()[0]
        is None
    )
    assert approve(author, ms, fid).status_code == 200  # the submitter still can


def test_approving_one_manuscript_does_not_publish_another_that_is_being_held(app, admin, author, eic) -> None:
    """A manuscript held back by an integrity case stays put when a different author approves; only its own
    approval, the EiC, or a new issue moves it."""
    new_issue(eic)
    held, editor_a = to_production(app, admin, author, eic)
    admin.execute(
        "INSERT INTO integrity_cases (manuscript_id, source, summary) VALUES (%s, 'test', 'under review')", (held,)
    )
    approve(author, held, send_proofs(editor_a, held))
    assert state_of(admin, held) == "PROOFING"
    admin.execute("UPDATE integrity_cases SET status = 'closed' WHERE manuscript_id = %s", (held,))
    other, editor_b = to_production(app, admin, author, eic)
    r = approve(author, other, send_proofs(editor_b, other))
    assert r.json()["state"] == "PUBLISHED"
    assert state_of(admin, held) == "PROOFING"


def test_the_doi_prefix_cannot_change_once_dois_exist(app, admin, author, eic) -> None:
    assert eic.put("/admin/settings/publication", json=GOOD_PUB).status_code == 200
    new_issue(eic)
    published_article(app, admin, author, eic)
    r = eic.put("/admin/settings/publication", json={**GOOD_PUB, "doi_prefix": "10.88888"})
    assert r.status_code == 409 and r.json()["code"] == "prefix_locked"
    assert eic.put("/admin/settings/publication", json={**GOOD_PUB, "depositor_name": "Renamed"}).status_code == 200


def test_validate_crossref_command_runs_stored_deposits_against_a_supplied_schema(
    app, admin, author, eic, app_url, tmp_path, monkeypatch, capsys
) -> None:
    """The plumbing for the OFFICIAL schema check. The two schemas here are tiny stand-ins written for the test; the real
    Crossref XSD was not available, so this proves the command works, not that the deposits satisfy Crossref."""
    from app import cli
    from app.config import Settings

    assert eic.put("/admin/settings/publication", json=GOOD_PUB).status_code == 200
    new_issue(eic, 8, 1)
    published_article(app, admin, author, eic)
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(env="test", database_url=app_url, cookie_secure=False))
    loose = tmp_path / "loose.xsd"
    loose.write_text(
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="http://www.crossref.org/schema/5.3.1">'
        '<xs:element name="doi_batch" type="xs:anyType"/></xs:schema>'
    )
    strict = tmp_path / "strict.xsd"
    strict.write_text(
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
        '<xs:element name="doi_batch"><xs:complexType/></xs:element></xs:schema>'
    )  # no namespace and an empty element: the real root fails it
    assert cli.main(["validate-crossref", "--xsd", str(strict)]) == 1
    assert "INVALID" in capsys.readouterr().out
    assert cli.main(["validate-crossref", "--xsd", str(loose)]) == 0
    assert "1 valid, 0 invalid" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["validate-crossref", "--xsd", str(tmp_path / "missing.xsd")])
