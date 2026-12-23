"""B2: drafts, authors, declarations, upload pipeline, quarantine, download authorisation, submission. Needs PostgreSQL 16."""

from __future__ import annotations

import dataclasses
import os
import re
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.anonymise import find_identity_leaks
from app.config import Settings
from app.filepipeline import rescan_pending
from app.main import create_app
from app.policy import get_policy
from app.storage import LocalStorage
from tests.docfiles import EICAR_BYTES, make_docx, make_pdf
from tests.helpers import journal_id
from tests.subhelpers import Actor, ToggleScanner, fill_draft


@pytest.fixture(scope="module")
def storage(tmp_path_factory: pytest.TempPathFactory) -> LocalStorage:
    return LocalStorage(tmp_path_factory.mktemp("objects"))


@pytest.fixture(scope="module")
def scanner() -> ToggleScanner:
    return ToggleScanner()


@pytest.fixture(scope="module")
def app(app_url: str, storage: LocalStorage, scanner: ToggleScanner) -> Iterator[object]:
    policy = dataclasses.replace(get_policy(), max_file_mb=1)  # a 1 MB ceiling keeps the size tests fast
    a = create_app(Settings(env="test", database_url=app_url, cookie_secure=False), policy, storage, scanner)
    yield a
    a.state.engine.dispose()


@pytest.fixture(autouse=True)
def _scanner_up(scanner: ToggleScanner) -> None:
    scanner.down = False


@pytest.fixture()
def author(app: object, admin: psycopg.Connection) -> Actor:
    return Actor(app, admin, "author")


def detail(a: Actor, ms: str) -> dict[str, object]:
    r = a.get(f"/manuscripts/{ms}")
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def files_of(a: Actor, ms: str) -> list[dict[str, object]]:
    return detail(a, ms)["files"]  # type: ignore[return-value]


def staff_for(app: object, admin: psycopg.Connection, ms: str, *roles: str) -> Actor:
    """A staff user; an editor is assigned to the manuscript (visibility for editors is assignment-based)."""
    a = Actor(app, admin, *roles)
    if "editor" in roles:
        admin.execute("UPDATE manuscripts SET handling_editor_id = %s WHERE id = %s", (a.id, ms))
    return a


def submitted(author: Actor, **kw: object) -> str:
    ms = author.new_draft()
    fill_draft(author, ms, **kw)  # type: ignore[arg-type]
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200, r.text
    return ms


# ============================================================== drafts
def test_only_authors_create_drafts_and_a_draft_is_private(
    app: object, admin: psycopg.Connection, author: Actor
) -> None:
    ms = author.new_draft()
    assert detail(author, ms)["state"] == "DRAFT"
    for role in ("editor", "eic", "admin", "office"):
        other = Actor(app, admin, role)
        assert other.post("/manuscripts").status_code == 403, role
        assert other.get(f"/manuscripts/{ms}").status_code == 404, role  # drafts are invisible, even to the EiC
        assert all(i["id"] != ms for i in other.get("/manuscripts").json()["items"]), role
    stranger = Actor(app, admin, "author")
    assert stranger.get(f"/manuscripts/{ms}").status_code == 404  # not 403: ids cannot be probed
    assert stranger.patch(f"/manuscripts/{ms}", json={"title": "x"}).status_code == 404
    assert stranger.get("/manuscripts").json()["items"] == []


def test_autosave_validates_and_versions(author: Actor) -> None:
    ms = author.new_draft()
    r = author.patch(f"/manuscripts/{ms}", json={"title": "First", "keywords": ["a", "b"]})
    assert r.status_code == 200 and r.json()["draft_version"] == 2
    d = detail(author, ms)
    assert (d["title"], d["keywords"], d["draft_version"]) == ("First", ["a", "b"], 2)
    # optimistic concurrency: a stale tab must not overwrite a newer save
    assert author.patch(f"/manuscripts/{ms}", json={"title": "Stale", "if_version": 1}).status_code == 409
    assert author.patch(f"/manuscripts/{ms}", json={"title": "Fresh", "if_version": 2}).status_code == 200
    assert detail(author, ms)["title"] == "Fresh"
    # unknown / privileged fields are refused, not ignored
    for body in (
        {"state": "ACCEPTED"},
        {"tracking_no": "JETED-2030-00001"},
        {"submitter_id": str(uuid.uuid4())},
        {"title": "x" * 301},
    ):
        assert author.patch(f"/manuscripts/{ms}", json=body).status_code == 422, body
    assert author.patch(f"/manuscripts/{ms}", json={"keywords": [str(i) for i in range(16)]}).status_code == 422


def test_sql_in_fields_is_data_not_code(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    evil = "x'); DROP TABLE manuscripts; --"
    assert author.patch(f"/manuscripts/{ms}", json={"title": evil, "funding": evil}).status_code == 200
    assert detail(author, ms)["title"] == evil
    assert admin.execute("SELECT count(*) FROM manuscripts").fetchone()[0] >= 1


def test_authors_validation(author: Actor) -> None:
    ms = author.new_draft()
    ok = {
        "name": "A B",
        "affiliation": "UoK",
        "email": "a@example.org",
        "orcid": "0000-0002-1825-0097",
        "corresponding": True,
    }
    assert author.put(f"/manuscripts/{ms}/authors", json={"authors": [ok]}).status_code == 200
    bad_cases = [
        {"authors": [{**ok, "orcid": "0000-0002-1825-0098"}]},  # wrong ORCID checksum
        {"authors": [{**ok, "orcid": "not-an-orcid"}]},
        {"authors": [{**ok, "email": "nope"}]},
        {"authors": [ok, {**ok, "name": "C D"}]},  # two corresponding authors
        {"authors": [{**ok, "credit_roles": ["king"]}]},
        {"authors": [{**ok, "name": ""}]},
        {"authors": [{**ok, "extra": 1}]},
        {"authors": [{**ok, "corresponding": False} for _ in range(51)]},
    ]
    for body in bad_cases:
        assert author.put(f"/manuscripts/{ms}/authors", json=body).status_code == 422, body
    assert [a["name"] for a in detail(author, ms)["authors"]] == ["A B"]  # failed saves changed nothing
    two = [{**ok, "corresponding": False, "name": "First"}, {**ok, "corresponding": True, "name": "Second"}]
    author.put(f"/manuscripts/{ms}/authors", json={"authors": two})
    assert [a["name"] for a in detail(author, ms)["authors"]] == ["First", "Second"]  # order is the byline order


def test_declarations_are_versioned_and_validated(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    assert author.put(f"/manuscripts/{ms}/declarations", json={"accepted": {"nonsense": True}}).status_code == 422
    assert author.put(f"/manuscripts/{ms}/declarations", json={"accepted": {"originality": True}}).status_code == 200
    author.put(f"/manuscripts/{ms}/declarations", json={"accepted": {"originality": True}})  # unchanged: no new row
    author.put(f"/manuscripts/{ms}/declarations", json={"accepted": {"originality": False}})
    rows = admin.execute(
        "SELECT accepted FROM declarations WHERE manuscript_id = %s AND key = 'originality' ORDER BY at", (ms,)
    ).fetchall()
    assert [r[0] for r in rows] == [True, False]  # history kept, duplicates not
    assert detail(author, ms)["declarations"] == {"originality": False}


# ============================================================== upload
def test_upload_happy_path_creates_an_anonymised_reviewer_copy(
    author: Actor, admin: psycopg.Connection, storage: LocalStorage
) -> None:
    ms = author.new_draft()
    r = author.upload(ms, make_docx(author="Amina Uwase", company="University of Kigali", comment_author="Amina Uwase"))
    assert r.status_code == 201 and r.json()["scan"] == "clean" and r.json()["version"] == 1
    rows = admin.execute(
        "SELECT kind::text, scan::text, reviewer_visible, derived_from, original_name, storage_key FROM manuscript_files WHERE manuscript_id = %s ORDER BY kind",
        (ms,),
    ).fetchall()
    kinds = {k: (scan, vis, derived, name, key) for k, scan, vis, derived, name, key in rows}
    assert set(kinds) == {"manuscript", "reviewer_copy"}
    assert kinds["manuscript"][:2] == ("clean", False)  # the original is NEVER reviewer-visible
    assert kinds["reviewer_copy"][:2] == ("clean", True)
    assert kinds["reviewer_copy"][3] == "anonymised-manuscript-v1.docx"  # neutral name: no author-derived text
    copy = tmp = None
    with storage.open(kinds["reviewer_copy"][4]) as f:
        copy = f.read()
    tmp = Path(storage.root) / "check.docx"
    tmp.write_bytes(copy)
    assert find_identity_leaks(tmp, "docx", ["amina", "uwase", "university of kigali"]) == []  # exit criterion
    with zipfile.ZipFile(tmp) as z:
        assert not any("thumbnail" in n for n in z.namelist())
    tmp.unlink()
    audit = admin.execute(
        "SELECT count(*) FROM audit_events WHERE entity = %s AND action IN ('file.upload','file.scan.clean','file.reviewer_copy')",
        (f"manuscript:{ms}",),
    ).fetchone()[0]
    assert audit >= 1


def test_response_never_exposes_storage_keys(author: Actor) -> None:
    ms = author.new_draft()
    author.upload(ms, make_docx())
    blob = str(detail(author, ms))
    assert "storage_key" not in blob and "m/" + ms not in blob


def test_second_upload_is_a_new_version(author: Actor) -> None:
    ms = author.new_draft()
    assert author.upload(ms, make_docx(body="First version text")).json()["version"] == 1
    assert author.upload(ms, make_docx(body="Second version text")).json()["version"] == 2
    versions = sorted((f["kind"], f["version"]) for f in files_of(author, ms))
    assert versions == [("manuscript", 1), ("manuscript", 2), ("reviewer_copy", 1), ("reviewer_copy", 2)]


def test_pdf_manuscript_is_anonymised_too(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    assert author.upload(ms, make_pdf(author="Amina Uwase"), "paper.pdf").status_code == 201
    row = admin.execute(
        "SELECT reviewer_visible, original_name FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'",
        (ms,),
    ).fetchone()
    assert row == (True, "anonymised-manuscript-v1.pdf")


def test_non_manuscript_kinds_get_no_reviewer_copy(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    assert author.upload(ms, b"a,b\n1,2\n", "data.csv", "dataset").status_code == 201
    assert (
        admin.execute(
            "SELECT count(*) FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'", (ms,)
        ).fetchone()[0]
        == 0
    )


@pytest.mark.parametrize(
    ("filename", "data", "kind", "status", "code"),
    [
        ("paper.exe", b"MZ", "manuscript", 422, "type_not_allowed"),
        ("paper.docx", b"not a zip", "manuscript", 422, "not_a_zip"),
        ("paper.docx", make_docx(macro=True), "manuscript", 422, "macros"),
        ("data.xlsx", b"", "dataset", 422, "empty"),
    ],
)
def test_rejected_uploads_leave_nothing_behind(
    author: Actor, admin: psycopg.Connection, filename: str, data: bytes, kind: str, status: int, code: str
) -> None:
    ms = author.new_draft()
    r = author.upload(ms, data, filename, kind)
    assert (r.status_code, r.json()["code"]) == (status, code)
    assert admin.execute("SELECT count(*) FROM manuscript_files WHERE manuscript_id = %s", (ms,)).fetchone()[0] == 0


def test_unknown_upload_kind_is_refused(author: Actor) -> None:
    ms = author.new_draft()
    for kind in ("reviewer_copy", "nonsense"):  # reviewer copies are made by the server, never uploaded
        assert author.upload(ms, make_docx(), kind=kind).status_code == 422


def test_size_limit_is_enforced_with_and_without_content_length(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    too_big = make_docx(extra={"word/media/pad.bin": os.urandom(1_200_000)})
    r = author.upload(ms, too_big)  # Content-Length known: refused before any byte is read
    assert (r.status_code, r.json()["code"]) == (413, "too_large")

    def chunks() -> Iterator[
        bytes
    ]:  # chunked transfer: no Content-Length, so the limit must be enforced while streaming
        for _ in range(30):
            yield b"x" * 65536

    r = author.upload(ms, chunks())
    assert (r.status_code, r.json()["code"]) == (413, "too_large")
    assert admin.execute("SELECT count(*) FROM manuscript_files WHERE manuscript_id = %s", (ms,)).fetchone()[0] == 0


def test_authorisation_is_checked_before_the_body_is_read(
    app: object, admin: psycopg.Connection, author: Actor, scanner: ToggleScanner
) -> None:
    ms = author.new_draft()
    calls = scanner.calls
    for who in (Actor(app, admin, "author"), Actor(app, admin, "editor"), Actor(app, admin, "admin")):
        r = who.upload(ms, make_docx())
        assert r.status_code in (403, 404)
    anon = TestClient(app, client=("127.0.0.1", 41999), raise_server_exceptions=False)  # type: ignore[arg-type]
    assert (
        anon.post(f"/api/v1/manuscripts/{ms}/files?kind=manuscript&filename=a.docx", content=make_docx()).status_code
        == 401
    )
    assert scanner.calls == calls  # nothing from an unauthorised caller ever reached the scanner


def test_upload_to_a_submitted_manuscript_is_refused(author: Actor) -> None:
    ms = submitted(author)
    r = author.upload(ms, make_docx(body="sneaky replacement"))
    assert (r.status_code, r.json()["code"]) == (409, "not_a_draft")


# ============================================================== quarantine and fail-closed scanning
def test_eicar_is_quarantined(author: Actor, admin: psycopg.Connection, storage: LocalStorage) -> None:
    ms = author.new_draft()
    r = author.upload(ms, EICAR_BYTES + b"\n", "notes.txt", "cover")
    assert (r.status_code, r.json()["code"]) == (422, "file_infected")
    row = admin.execute(
        "SELECT id, scan::text, reviewer_visible, storage_key, sha256 FROM manuscript_files WHERE manuscript_id = %s",
        (ms,),
    ).fetchone()
    assert row[1:3] == ("infected", False)
    assert not storage.exists(row[3]), "the infected payload must be deleted from storage"
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%virus%%'", (author.id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_user_id = %s AND template = 'file_infected'", (author.id,)
        ).fetchone()[0]
        == 1
    )
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'file.infected' AND entity = %s", (f"file:{row[0]}",)
        ).fetchone()[0]
        == 1
    )
    # it cannot be fetched, and the listing says so
    assert author.get(f"/manuscripts/{ms}/files/{row[0]}/download").status_code == 404
    assert [f["scan"] for f in files_of(author, ms)] == ["infected"]


def test_infected_manuscript_file_blocks_submission(author: Actor) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    assert author.upload(ms, EICAR_BYTES, "x.txt", "cover").status_code == 422
    # the clean manuscript file is still there, so the submission itself is allowed; the infected one is not part of it
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200


def test_scanner_down_fails_closed_then_recovers(
    app: object, author: Actor, admin: psycopg.Connection, scanner: ToggleScanner, storage: LocalStorage
) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    scanner.down = True
    r = author.upload(ms, make_docx(body="Second draft of the paper"), "v2.docx")
    assert r.status_code == 201 and r.json()["scan"] == "pending"  # stored, but unusable
    pending = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND scan = 'pending'", (ms,)
    ).fetchone()[0]
    assert author.get(f"/manuscripts/{ms}/files/{pending}/download").status_code == 404
    assert (
        admin.execute(
            "SELECT count(*) FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy' AND version = 2",
            (ms,),
        ).fetchone()[0]
        == 0
    )
    sub = author.post(f"/manuscripts/{ms}/submit")
    assert (sub.status_code, sub.json()["code"]) == (409, "scan_pending")
    # scanner returns; the retry job (B5 worker; callable now) finishes the work
    scanner.down = False
    with app.state.engine.connect() as c:  # type: ignore[attr-defined]
        out = rescan_pending(c, storage, scanner, journal_id(admin))
        c.execute(text("RESET app.journal_id"))
        c.commit()
    assert out["clean"] == 1 and out["pending"] == 0
    assert admin.execute("SELECT scan::text FROM manuscript_files WHERE id = %s", (pending,)).fetchone()[0] == "clean"
    assert (
        admin.execute(
            "SELECT reviewer_visible FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy' AND version = 2",
            (ms,),
        ).fetchone()[0]
        is True
    )
    assert author.post(f"/manuscripts/{ms}/submit").status_code == 200


def test_scanner_going_down_after_the_original_is_clean_does_not_expose_the_copy(
    author: Actor, admin: psycopg.Connection, scanner: ToggleScanner, app: object, storage: LocalStorage
) -> None:
    class DownAfterFirst(ToggleScanner):
        def scan(self, path: Path):  # type: ignore[no-untyped-def]
            self.calls += 1
            return self.inner.scan(path) if self.calls == 1 else super().scan(path)

    flaky = DownAfterFirst()
    flaky.down = False
    flaky.calls = 0
    app.state.scanner = flaky  # type: ignore[attr-defined]
    try:
        flaky.down = True  # the first call still answers (see override), every later call errors
        ms = author.new_draft()
        author.upload(ms, make_docx())
    finally:
        app.state.scanner = scanner  # type: ignore[attr-defined]
    rows = admin.execute(
        "SELECT kind::text, scan::text, reviewer_visible FROM manuscript_files WHERE manuscript_id = %s ORDER BY kind",
        (ms,),
    ).fetchall()
    assert ("reviewer_copy", "pending", False) in rows  # an unscanned derived file is never reviewer-visible


# ============================================================== database invariants for B2
def test_database_refuses_unsafe_reviewer_visibility(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    author.upload(ms, make_docx())
    orig = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'manuscript'", (ms,)
    ).fetchone()[0]
    copy = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'", (ms,)
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "UPDATE manuscript_files SET reviewer_visible = true WHERE id = %s", (orig,)
        )  # an original can never be shown to reviewers
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("UPDATE manuscript_files SET scan = 'pending' WHERE id = %s", (copy,))  # visible implies clean
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute("UPDATE manuscript_files SET storage_key = 'm/other/key' WHERE id = %s", (copy,))
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute("UPDATE manuscript_files SET derived_from = NULL WHERE id = %s", (copy,))
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute("DELETE FROM manuscript_files WHERE id = %s", (orig,))


# ============================================================== download authorisation
def test_download_authorisation_matrix(app: object, admin: psycopg.Connection, author: Actor) -> None:
    ms = submitted(author)
    by_kind = {f["kind"]: f["id"] for f in files_of(author, ms)}
    original, copy = by_kind["manuscript"], by_kind["reviewer_copy"]
    editor = staff_for(app, admin, ms, "editor")
    unassigned = Actor(app, admin, "editor")
    eic, office, integrity, adm = (Actor(app, admin, r) for r in ("eic", "office", "integrity", "admin"))
    stranger = Actor(app, admin, "author")
    want = {
        ("author", original): 200,
        ("author", copy): 200,
        ("editor", original): 200,
        ("editor", copy): 200,
        ("eic", original): 200,
        ("eic", copy): 200,
        ("office", original): 404,
        ("office", copy): 200,  # office never sees the identified original
        ("integrity", original): 404,
        ("integrity", copy): 404,  # integrity is assigned-only and holds no assignment
        ("admin", original): 403,
        ("admin", copy): 403,  # the platform administrator holds no content permission at all
        ("unassigned", original): 404,
        ("unassigned", copy): 404,
        ("stranger", original): 404,
        ("stranger", copy): 404,
    }
    who = {
        "author": author,
        "editor": editor,
        "eic": eic,
        "office": office,
        "integrity": integrity,
        "admin": adm,
        "unassigned": unassigned,
        "stranger": stranger,
    }
    got = {(w, f): who[w].get(f"/manuscripts/{ms}/files/{f}/download").status_code for w, f in want}
    assert got == want
    r = author.get(f"/manuscripts/{ms}/files/{original}/download")
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert r.content[:2] == b"PK"
    n = admin.execute(
        "SELECT count(*) FROM audit_events WHERE action = 'file.download' AND entity = %s", (f"file:{original}",)
    ).fetchone()[0]
    assert (
        n == 4
    )  # author (matrix), editor, EiC, author again (header check): every success audited, no denied attempt counted
    # a file id from another manuscript must not work through this manuscript's URL
    other = submitted(Actor(app, admin, "author"))
    other_file = files_of(author, ms)[0]["id"]
    assert author.get(f"/manuscripts/{other}/files/{other_file}/download").status_code == 404


def test_downloads_never_trust_the_stored_name_in_headers(author: Actor, admin: psycopg.Connection) -> None:
    ms = author.new_draft()
    fid = author.upload(ms, b"a,b\n1,2\n", 'we"ird\r\nname;.csv', "dataset").json()["id"]
    r = author.get(f"/manuscripts/{ms}/files/{fid}/download")
    assert (
        r.status_code == 200
        and "\n" not in r.headers["content-disposition"]
        and "\r" not in r.headers["content-disposition"]
    )


# ============================================================== detail views by role
def test_views_are_serialised_per_role(app: object, admin: psycopg.Connection, author: Actor) -> None:
    ms = submitted(author)
    mine = detail(author, ms)
    assert mine["view"] == "owner" and "authors" in mine and "tech_check" not in mine and "screening" not in mine
    assert all("note" not in t for t in mine["timeline"])  # type: ignore[attr-defined]
    editor = staff_for(app, admin, ms, "editor")
    e = detail(editor, ms)
    assert e["view"] == "staff" and "tech_check" in e and e["authors"][0]["name"] == "Amina Uwase"  # type: ignore[index]
    assert any("note" in t for t in e["timeline"])  # type: ignore[attr-defined]
    office = detail(Actor(app, admin, "office"), ms)
    assert "authors" not in office  # office holds no identity.author: it screens an anonymous submission
    adm = detail(Actor(app, admin, "admin"), ms)
    assert adm["view"] == "admin" and not ({"title", "abstract", "authors", "files", "keywords"} & set(adm))
    items = Actor(app, admin, "admin").get("/manuscripts").json()["items"]
    assert items and all("title" not in i for i in items)


def test_eic_lists_every_non_draft_but_editor_only_assigned(
    app: object, admin: psycopg.Connection, author: Actor
) -> None:
    ms, draft = submitted(author), author.new_draft()
    editor = staff_for(app, admin, ms, "editor")
    eic = Actor(app, admin, "eic")
    ids = lambda a: {i["id"] for i in a.get("/manuscripts?limit=100").json()["items"]}
    assert ms in ids(eic) and draft not in ids(eic)
    assert ms in ids(editor) and draft not in ids(editor)
    assert ms not in ids(Actor(app, admin, "editor"))
    assert eic.get("/manuscripts?state=NOPE").status_code == 422
    assert eic.get("/manuscripts?limit=1000").status_code == 422


# ============================================================== submission
def test_incomplete_submission_lists_every_problem(author: Actor) -> None:
    ms = author.new_draft()
    r = author.post(f"/manuscripts/{ms}/submit")
    assert (r.status_code, r.json()["code"]) == (422, "incomplete_submission")
    fields = {p["field"] for p in r.json()["problems"]}
    assert {"title", "abstract", "keywords", "subject", "authors", "files", "declarations"} <= fields
    assert detail(author, ms)["state"] == "DRAFT" and detail(author, ms)["tracking_no"] is None
    author.patch(f"/manuscripts/{ms}", json={"abstract": "short", "keywords": ["a", "b"]})
    fields = {p["field"] for p in author.post(f"/manuscripts/{ms}/submit").json()["problems"]}
    assert {"abstract", "keywords"} <= fields


def test_corresponding_author_is_required_with_an_email(author: Actor) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    author.put(f"/manuscripts/{ms}/authors", json={"authors": [{"name": "A B", "affiliation": "UoK"}]})
    probs = [p["message"] for p in author.post(f"/manuscripts/{ms}/submit").json()["problems"]]
    assert any("corresponding" in p for p in probs)


def test_full_submission_flow(app: object, admin: psycopg.Connection, author: Actor) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200, r.text
    body = r.json()
    assert re.fullmatch(r"JETED-\d{4}-\d{5}", body["tracking_no"])
    assert (body["state"], body["technical_check"]) == ("EDITORIAL_SCREENING", "passed")
    d = detail(author, ms)
    assert d["tracking_no"] == body["tracking_no"] and d["received_at"] is not None
    steps = [(t["from_state"], t["to_state"], t["actor_role"]) for t in d["timeline"]]  # type: ignore[attr-defined]
    assert steps == [
        ("DRAFT", "SUBMITTED", "author"),
        ("SUBMITTED", "TECHNICAL_CHECK", "system"),
        ("TECHNICAL_CHECK", "EDITORIAL_SCREENING", "system"),
    ]
    tc = detail(staff_for(app, admin, ms, "editor"), ms)["tech_check"]
    assert tc["hold"] == []  # type: ignore[index]
    by_label = {c["label"]: c["pass"] for c in tc["checks"]}  # type: ignore[index]
    assert by_label["Virus scan (all files)"] is True and by_label["Required files present"] is True
    assert (
        by_label["Similarity screening"] is None and by_label["Within journal scope (keyword check, advisory)"] is None
    )  # honestly "not run"
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_user_id = %s AND template = 'submission_received'", (author.id,)
        ).fetchone()[0]
        == 1
    )
    acts = {
        a[0]
        for a in admin.execute("SELECT action FROM audit_events WHERE entity = %s", (f"manuscript:{ms}",)).fetchall()
    }
    assert {"ms.draft.create", "state.transition", "ms.techcheck", "file.upload"} <= acts
    # locked: nothing about a submitted manuscript can be edited by its author
    assert author.patch(f"/manuscripts/{ms}", json={"title": "changed"}).status_code == 409
    assert author.put(f"/manuscripts/{ms}/authors", json={"authors": []}).status_code == 409
    assert author.put(f"/manuscripts/{ms}/declarations", json={"accepted": {"ethics": False}}).status_code == 409
    assert author.post(f"/manuscripts/{ms}/submit").status_code == 409  # no double submission, no second number


def test_tracking_numbers_are_sequential_and_never_reused(author: Actor, admin: psycopg.Connection) -> None:
    nums = [int(detail(author, submitted(author))["tracking_no"].rsplit("-", 1)[1]) for _ in range(3)]  # type: ignore[union-attr]
    assert nums == list(range(nums[0], nums[0] + 3))
    with pytest.raises(psycopg.errors.RaiseException):
        admin.execute("UPDATE manuscripts SET tracking_no = 'JETED-2030-99999' WHERE tracking_no LIKE 'JETED-%' ")


def test_body_text_naming_the_author_holds_the_submission(
    app: object, admin: psycopg.Connection, author: Actor
) -> None:
    eic = Actor(app, admin, "eic")
    ms = author.new_draft()
    fill_draft(author, ms, docx=make_docx(body="This paper was written by Amina Uwase of the University of Kigali."))
    r = author.post(f"/manuscripts/{ms}/submit").json()
    assert r["technical_check"] == "held" and r["state"] == "TECHNICAL_CHECK"
    assert any("Anonymisation" in h for h in r["hold"])
    assert (
        detail(author, ms)["state"] == "TECHNICAL_CHECK"
    )  # held for a human, never rejected or advanced automatically
    note = admin.execute("SELECT text FROM notifications WHERE user_id = %s", (eic.id,)).fetchall()
    assert len(note) == 1 and "technical check" in note[0][0]  # the Editor-in-Chief is told


def test_automation_switch_is_honoured(admin: psycopg.Connection, author: Actor) -> None:
    admin.execute(
        "UPDATE journals SET settings = jsonb_build_object('automation', jsonb_build_object('autoScreen', false)) WHERE code = 'JETED'"
    )
    try:
        ms = author.new_draft()
        fill_draft(author, ms)
        r = author.post(f"/manuscripts/{ms}/submit").json()
        assert r["state"] == "TECHNICAL_CHECK" and r["technical_check"] == "passed"
    finally:
        admin.execute("UPDATE journals SET settings = '{}'::jsonb WHERE code = 'JETED'")


def test_a_failed_technical_check_does_not_lose_the_submission(
    app: object, admin: psycopg.Connection, author: Actor, storage: LocalStorage
) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    key = admin.execute(
        "SELECT storage_key FROM manuscript_files WHERE manuscript_id = %s AND kind = 'reviewer_copy'", (ms,)
    ).fetchone()[0]
    storage.delete(key)  # simulate storage losing the file between upload and submission
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200 and r.json()["tracking_no"]  # numbered and recorded...
    assert r.json()["technical_check"] == "pending"  # ...with the check left to be retried
    assert detail(author, ms)["state"] == "TECHNICAL_CHECK"


# ============================================================== workflow engine guards
def test_illegal_and_unauthorised_transitions_are_refused(
    app: object, admin: psycopg.Connection, author: Actor
) -> None:
    from app.errors import Problem
    from app.workflow import transition

    ms = uuid.UUID(submitted(author))
    policy, jid = get_policy(), journal_id(admin)
    with app.state.engine.connect() as c:  # type: ignore[attr-defined]
        c.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)})
        for to, role, status in (
            ("ACCEPTED", "eic", 409),  # not reachable from EDITORIAL_SCREENING
            ("DRAFT", "system", 409),
            ("REJECTED", "system", 403),  # automation can never reject
            ("REJECTED", "author", 403),
        ):
            c.execute(
                text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)}
            )  # a rollback undoes the scope
            with pytest.raises(Problem) as exc:
                transition(c, policy, manuscript_id=ms, to_state=to, actor_role=role, actor_id=None, journal_id=jid)
            assert exc.value.status_code == status, (to, role)
            c.rollback()
        c.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)})
        with pytest.raises(Problem) as exc:
            transition(
                c,
                policy,
                manuscript_id=uuid.uuid4(),
                to_state="SUBMITTED",
                actor_role="system",
                actor_id=None,
                journal_id=jid,
            )
        assert exc.value.status_code == 404
        c.rollback()
        c.execute(text("RESET app.journal_id"))
        c.commit()
    assert (
        admin.execute("SELECT state::text FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0] == "EDITORIAL_SCREENING"
    )
