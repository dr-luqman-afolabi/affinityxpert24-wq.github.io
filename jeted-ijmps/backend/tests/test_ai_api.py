"""B7a: scope hint, reference check, the human decision, the AI switches — over HTTP against real PostgreSQL."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from tests.docfiles import make_docx
from tests.reviewhelpers import app, assigned, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor

BODY = (
    "References: Smith 2020, https://doi.org/10.1000/real.1 ; Jones 2019, doi:10.1000/ghost.2 ; again 10.1000/real.1."
)


class Registry:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def lookup(self, doi: str) -> dict[str, Any] | None:
        self.asked.append(doi)
        return {"title": "A real paper"} if doi.endswith("real.1") else None


@pytest.fixture()
def registry(app: Any) -> Any:
    reg = Registry()
    old = app.state.crossref
    app.state.crossref = reg
    yield reg
    app.state.crossref = old


@pytest.fixture(autouse=True)
def _switches(app: Any, admin: psycopg.Connection) -> Any:
    admin.execute("UPDATE journals SET settings = settings - 'ai' WHERE code = 'JETED'")
    app.state.settings.ai_external_allowed = False
    yield
    app.state.settings.ai_external_allowed = False


def paper(app: Any, admin: psycopg.Connection, author: Actor, eic: Actor) -> tuple[str, Actor]:
    return assigned(app, admin, author, eic, docx=make_docx(body=BODY))


def log(admin: psycopg.Connection, ms: str) -> list[tuple[Any, ...]]:
    return admin.execute(
        "SELECT purpose, external, data_class, accepted_by_human FROM ai_invocations WHERE manuscript_id = %s ORDER BY id",
        (ms,),
    ).fetchall()


def test_scope_hint_is_advisory_logged_and_audited(app, admin, author, eic) -> None:
    ms, editor = paper(app, admin, author, eic)
    r = editor.post(f"/manuscripts/{ms}/ai/scope-hint")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["advisory"] is True and "enterprise" in j["hits"] and j["flag"] is False
    assert log(admin, ms) == [("scope_hint", False, "derived", None)]
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE action = 'ai.invoke' AND entity = %s", (f"manuscript:{ms}",)
        ).fetchone()[0]
        == 1
    )
    admin.execute("UPDATE journals SET settings = jsonb_set(settings, '{ai}', '{\"scopeTerms\": [\"pottery\"]}')")
    assert editor.post(f"/manuscripts/{ms}/ai/scope-hint").json()["flag"] is True  # the journal's own terms apply


def test_only_the_handling_staff_may_use_it_and_never_the_author(app, admin, author, eic) -> None:
    ms, editor = paper(app, admin, author, eic)
    others = (author, Actor(app, admin, "reviewer"), Actor(app, admin, "author"), Actor(app, admin, "office"))
    for who in (*others, Actor(app, admin, "editor")):  # the last is an editor who was not assigned
        assert who.post(f"/manuscripts/{ms}/ai/scope-hint").status_code in (403, 404)
        assert who.post(f"/manuscripts/{ms}/ai/reference-check", json={}).status_code in (403, 404)
        assert who.get(f"/manuscripts/{ms}/ai/history").status_code in (403, 404)
    assert log(admin, ms) == []
    assert editor.post(f"/manuscripts/{ms}/ai/scope-hint").status_code == 200
    assert eic.post(f"/manuscripts/{ms}/ai/scope-hint").status_code == 200


def test_reference_check_reads_syntax_without_leaving_the_system(app, admin, author, eic, registry) -> None:
    ms, editor = paper(app, admin, author, eic)
    r = editor.post(f"/manuscripts/{ms}/ai/reference-check", json={})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["external"] is False and j["dois_found"] == 2 and {i["status"] for i in j["items"]} == {"unchecked"}
    assert next(i for i in j["items"] if i["doi"] == "10.1000/real.1")["occurrences"] == 2
    assert registry.asked == []
    assert log(admin, ms) == [("reference_check", False, "derived", None)]


def test_registry_lookup_needs_both_switches(app, admin, author, eic, registry) -> None:
    ms, editor = paper(app, admin, author, eic)
    off = editor.post(f"/manuscripts/{ms}/ai/reference-check", json={"lookup": True})
    assert off.status_code == 409 and off.json()["code"] == "external_lookup_off"
    assert (
        eic.put("/admin/settings/ai", json={"reference_lookup": True}).status_code == 200
    )  # journal on, deployment off
    r = editor.post(f"/manuscripts/{ms}/ai/reference-check", json={"lookup": True})
    assert r.status_code == 409 and r.json()["deployment_allows"] is False and r.json()["journal_allows"] is True
    app.state.settings.ai_external_allowed = True  # deployment on
    assert eic.put("/admin/settings/ai", json={"reference_lookup": False}).status_code == 200  # journal off again
    assert editor.post(f"/manuscripts/{ms}/ai/reference-check", json={"lookup": True}).status_code == 409
    assert registry.asked == [] and log(admin, ms) == []


def test_registry_lookup_sends_only_dois_and_is_logged_as_external(app, admin, author, eic, registry) -> None:
    ms, editor = paper(app, admin, author, eic)
    app.state.settings.ai_external_allowed = True
    assert eic.put("/admin/settings/ai", json={"reference_lookup": True}).json()["external_lookup_effective"] is True
    r = editor.post(f"/manuscripts/{ms}/ai/reference-check", json={"lookup": True})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["external"] is True and (j["registered"], j["not_found"], j["errors"]) == (1, 1, 0)
    assert sorted(registry.asked) == ["10.1000/ghost.2", "10.1000/real.1"]  # strings only, once each
    assert log(admin, ms) == [("reference_check", True, "identifiers_only", None)]
    stored = admin.execute("SELECT result::text FROM ai_invocations WHERE manuscript_id = %s", (ms,)).fetchone()[0]
    assert "Amina" not in stored and "digital payment" not in stored  # nothing of the manuscript but its DOIs


def test_a_failing_registry_does_not_fail_the_request(app, admin, author, eic, registry) -> None:
    ms, editor = paper(app, admin, author, eic)
    app.state.settings.ai_external_allowed = True
    eic.put("/admin/settings/ai", json={"reference_lookup": True})

    class Down:
        def lookup(self, doi: str) -> dict[str, Any] | None:
            raise ConnectionError("no route")

    app.state.crossref = Down()
    r = editor.post(f"/manuscripts/{ms}/ai/reference-check", json={"lookup": True})
    assert r.status_code == 200 and r.json()["errors"] == 2 and r.json()["registered"] == 0


def test_the_human_records_whether_the_hint_was_used_once(app, admin, author, eic) -> None:
    ms, editor = paper(app, admin, author, eic)
    inv = editor.post(f"/manuscripts/{ms}/ai/scope-hint").json()["invocation_id"]
    assert author.post(f"/ai/invocations/{inv}/decision", json={"accepted": True}).status_code in (403, 404)
    assert editor.post(f"/ai/invocations/{inv}/decision", json={"accepted": False}).json() == {
        "id": inv,
        "accepted": False,
    }
    assert editor.post(f"/ai/invocations/{inv}/decision", json={"accepted": True}).json()["code"] == "already_decided"
    assert log(admin, ms)[0][3] is False
    h = editor.get(f"/manuscripts/{ms}/ai/history").json()["items"]
    assert h[0]["accepted_by_human"] is False and h[0]["purpose"] == "scope_hint"
    assert (
        Actor(app, admin, "editor").post(f"/ai/invocations/{inv}/decision", json={"accepted": True}).status_code == 404
    )


def test_reviewer_matching_is_logged_with_its_data_class(app, admin, author, eic) -> None:
    ms, editor = paper(app, admin, author, eic)
    assert editor.get(f"/manuscripts/{ms}/reviewer-suggestions").status_code == 200
    assert log(admin, ms) == [("reviewer_matching", False, "derived", None)]


def test_a_manuscript_without_a_readable_file_is_refused_cleanly(app, admin, author, eic) -> None:
    ms, editor = paper(app, admin, author, eic)
    admin.execute(
        "UPDATE manuscript_files SET scan = 'pending' WHERE manuscript_id = %s AND kind = 'manuscript'", (ms,)
    )
    r = editor.post(f"/manuscripts/{ms}/ai/reference-check", json={})
    assert r.status_code == 409 and r.json()["code"] == "no_clean_file"


def test_ai_settings_are_for_the_eic_and_validated(app, admin, author, eic) -> None:
    assert Actor(app, admin, "editor").put("/admin/settings/ai", json={"reference_lookup": True}).status_code == 403
    assert eic.put("/admin/settings/ai", json={"reference_lookup": True, "scope_terms": ["x"]}).status_code == 422
    assert eic.put(
        "/admin/settings/ai", json={"reference_lookup": True, "scope_terms": ["Pottery", " pottery "]}
    ).json()["scope_terms"] == ["pottery"]
    assert eic.get("/admin/settings/ai").json()["deployment_allows_external"] is False
    assert eic.put("/admin/settings/ai", json={"nonsense": 1}).status_code == 422


def test_the_technical_check_shows_the_scope_hint_but_never_holds_for_it(app, admin, author, eic) -> None:
    ms, _ = paper(app, admin, author, eic)
    checks = admin.execute("SELECT tech_check FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]["checks"]
    scope = next(c for c in checks if c["label"].startswith("Within journal scope"))
    assert scope["pass"] is None and scope["detail"].startswith("Advisory: matched")
    assert "NOT RUN" not in scope["detail"]


def test_history_shows_only_that_manuscripts_log(app, admin, author, eic) -> None:
    first, editor = paper(app, admin, author, eic)
    other, editor2 = paper(app, admin, author, eic)
    editor.post(f"/manuscripts/{first}/ai/scope-hint")
    editor2.post(f"/manuscripts/{other}/ai/scope-hint")
    editor2.post(f"/manuscripts/{other}/ai/reference-check", json={})
    assert [i["purpose"] for i in editor.get(f"/manuscripts/{first}/ai/history").json()["items"]] == ["scope_hint"]
    assert len(editor2.get(f"/manuscripts/{other}/ai/history").json()["items"]) == 2
