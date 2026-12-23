"""B7a: the pure parts of the AI gateway — scope hint, DOI extraction, the reference check with a fake registry."""

from __future__ import annotations

from typing import Any

import pytest

from app import ai


def test_scope_hint_counts_terms_in_title_abstract_keywords_and_subject() -> None:
    r = ai.scope_hint(
        "Mobile money and SME growth", "A study of trade.", ["Africa"], None, list(ai.DEFAULT_SCOPE_TERMS)
    )
    assert {"mobile money", "sme", "trade", "africa"} <= set(r["hits"]) and r["flag"] is False
    few = ai.scope_hint("Medieval pottery", "Clay.", ["pottery"], "Archaeology", list(ai.DEFAULT_SCOPE_TERMS))
    assert few["hits"] == [] and few["flag"] is True
    one = ai.scope_hint("Digital", "", [], None, list(ai.DEFAULT_SCOPE_TERMS))
    assert one["flag"] is True  # one term is below the threshold of two
    two = ai.scope_hint("Digital trade", "", [], None, list(ai.DEFAULT_SCOPE_TERMS))
    assert len(two["hits"]) == 2 and two["flag"] is False  # exactly the threshold passes


def test_scope_terms_can_be_replaced_per_journal() -> None:
    assert ai.ai_settings({"ai": {"scopeTerms": [" Pottery ", ""]}})["scopeTerms"] == ["pottery"]
    assert ai.ai_settings(None)["scopeTerms"] == list(ai.DEFAULT_SCOPE_TERMS)
    assert ai.ai_settings({})["referenceLookup"] is False


def test_dois_are_found_normalised_and_counted() -> None:
    body = (
        "See https://doi.org/10.1000/ABC.123, and (10.1000/abc.123); also doi:10.5555/xyz-9. "
        "Not a DOI: 10.12/short or 11.1000/nope. Quoted “10.7777/q.1”."
    )
    assert ai.extract_dois(body) == [("10.1000/abc.123", 2), ("10.5555/xyz-9", 1), ("10.7777/q.1", 1)]


class Registry:
    def __init__(self, known: dict[str, str], fail: set[str] | None = None) -> None:
        self.known, self.fail, self.asked = known, fail or set(), []

    def lookup(self, doi: str) -> dict[str, Any] | None:
        self.asked.append(doi)
        if doi in self.fail:
            raise TimeoutError("registry down")
        return {"title": self.known[doi]} if doi in self.known else None


def test_reference_check_without_a_registry_only_reads_syntax() -> None:
    r = ai.check_references("10.1000/a.1 and 10.1000/a.2", None)
    assert r["dois_found"] == 2 and r["looked_up"] == 0 and {i["status"] for i in r["items"]} == {"unchecked"}


def test_reference_check_reports_registered_missing_and_failing_dois() -> None:
    reg = Registry({"10.1000/a.1": "A real title"}, fail={"10.1000/a.3"})
    r = ai.check_references("10.1000/a.1 10.1000/a.2 10.1000/a.3", reg)
    by = {i["doi"]: i for i in r["items"]}
    assert by["10.1000/a.1"]["status"] == "registered" and by["10.1000/a.1"]["title"] == "A real title"
    assert by["10.1000/a.2"]["status"] == "not_found" and by["10.1000/a.3"]["status"] == "error"
    assert (r["registered"], r["not_found"], r["errors"]) == (1, 1, 1)


def test_a_run_is_bounded() -> None:
    body = " ".join(f"10.1000/x.{i}" for i in range(ai.MAX_DOIS + 20))
    reg = Registry({})
    r = ai.check_references(body, reg)
    assert r["truncated"] is True and r["dois_found"] == ai.MAX_DOIS and len(reg.asked) == ai.MAX_LOOKUPS
    assert [i["status"] for i in r["items"]].count("unchecked") == ai.MAX_DOIS - ai.MAX_LOOKUPS


def test_the_gateway_refuses_external_calls_that_carry_content() -> None:
    import uuid

    for cls in ("derived", "manuscript_text"):
        with pytest.raises(ai.AiPolicyError):
            ai.log_invocation(
                None,  # type: ignore[arg-type]  # refused before the database is touched
                purpose="x",
                model="m",
                external=True,
                data_class=cls,
                journal_id=uuid.uuid4(),
                manuscript_id=None,
                actor_id=uuid.uuid4(),
            )
    with pytest.raises(ai.AiPolicyError):
        ai.log_invocation(
            None,  # type: ignore[arg-type]
            purpose="x",
            model="m",
            external=False,
            data_class="secret",
            journal_id=uuid.uuid4(),
            manuscript_id=None,
            actor_id=uuid.uuid4(),
        )
