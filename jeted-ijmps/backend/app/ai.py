"""The AI gateway: advisory, local-first helpers and the one place that records them.

Rules (plan §5.6, PRD "Use of artificial intelligence"):
* Nothing here accepts, rejects, scores or ranks a person's work for a decision. Output is a hint; a human records whether they used it.
* No manuscript text leaves the system. The only external call is a DOI-registry lookup, it sends DOI strings only
  (`data_class = 'identifiers_only'`), it is OFF by default, and it needs two switches: the deployment (`JETED_AI_EXTERNAL_ALLOWED`)
  and the journal (settings `ai.referenceLookup`, set by the Editor-in-Chief or administrator).
* Every call is a row in `ai_invocations`. The database refuses an external row that is not identifiers-only (migration 0009).
* This module holds no credentials for decision endpoints and imports nothing from the workflow.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from sqlalchemy import Connection, text

# The journal's scope terms (mirrors the prototype's site/js/config.js); a journal may override them in settings.ai.scopeTerms.
DEFAULT_SCOPE_TERMS: tuple[str, ...] = (
    "enterprise",
    "entrepreneurship",
    "msme",
    "sme",
    "technology",
    "digital",
    "fintech",
    "finance",
    "economic",
    "development",
    "trade",
    "innovation",
    "artificial intelligence",
    "productivity",
    "financial inclusion",
    "mobile money",
    "africa",
    "regional",
    "policy",
    "labour",
    "remittances",
    "cooperative",
    "procurement",
    "skills",
)
SCOPE_MIN_HITS = 2  # the prototype flags a manuscript matching fewer than two terms
MAX_DOIS = 150  # one run never reads or looks up more than this
MAX_LOOKUPS = 60
EXTERNAL_OK = ("none", "identifiers_only")
DATA_CLASSES = ("none", "identifiers_only", "derived", "manuscript_text")


class AiPolicyError(Exception):
    """Raised before anything is sent or stored if a call would break the data rules."""


def log_invocation(
    conn: Connection,
    *,
    purpose: str,
    model: str,
    external: bool,
    data_class: str,
    journal_id: uuid.UUID,
    manuscript_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    result: dict[str, Any] | None = None,
) -> int:
    if data_class not in DATA_CLASSES:
        raise AiPolicyError(f"unknown data class {data_class!r}")
    if external and data_class not in EXTERNAL_OK:
        raise AiPolicyError("an external call may carry identifiers only, never manuscript content")
    return int(
        conn.execute(
            text(
                "INSERT INTO ai_invocations (purpose, model, external, data_class, journal_id, manuscript_id, actor_id, result) "
                "VALUES (:p, :m, :e, :d, :j, :ms, :a, CAST(:r AS jsonb)) RETURNING id"
            ),
            {
                "p": purpose,
                "m": model,
                "e": external,
                "d": data_class,
                "j": journal_id,
                "ms": manuscript_id,
                "a": actor_id,
                "r": json.dumps(result) if result is not None else None,
            },
        ).scalar_one()
    )


# ------------------------------------------------------------------ journal settings
def ai_settings(journal_settings: dict[str, Any] | None) -> dict[str, Any]:
    ai = (journal_settings or {}).get("ai") or {}
    terms = ai.get("scopeTerms")
    return {
        "referenceLookup": bool(ai.get("referenceLookup", False)),
        "scopeTerms": [str(t).strip().lower() for t in terms if str(t).strip()] if terms else list(DEFAULT_SCOPE_TERMS),
    }


# ------------------------------------------------------------------ scope hint
def scope_hint(
    title: str, abstract: str, keywords: Sequence[str], subject: str | None, terms: Sequence[str]
) -> dict[str, Any]:
    """Which of the journal's scope terms appear in the title, abstract, keywords and subject. Advisory only."""
    haystack = " ".join([title, abstract, " ".join(keywords), subject or ""]).lower()
    hits = [t for t in terms if t in haystack]
    return {"hits": hits, "flag": len(hits) < SCOPE_MIN_HITS, "terms_checked": len(terms), "min_hits": SCOPE_MIN_HITS}


# ------------------------------------------------------------------ reference / DOI check
_DOI = re.compile(r"\b10\.\d{4,9}/[^\s\"<>]+", re.IGNORECASE)
_TRAIL = ".,;:)]}'’”"


def extract_dois(body: str) -> list[tuple[str, int]]:
    """DOI strings found in the text, normalised to lower case, with how many times each occurs (first-seen order)."""
    seen: dict[str, int] = {}
    for m in _DOI.finditer(body):
        doi = m.group(0).rstrip(_TRAIL).lower()
        if "/" in doi and len(doi) > 8:
            seen[doi] = seen.get(doi, 0) + 1
    return list(seen.items())


class ReferenceLookup(Protocol):
    def lookup(self, doi: str) -> dict[str, Any] | None:
        """The registry's public record of this DOI, or None if it is not registered. Raise on any failure."""


class CrossrefLookup:
    """Public Crossref REST API. Sends the DOI string only (in the path) and a contact address in the User-Agent."""

    BASE = "https://api.crossref.org/works/"

    def __init__(self, contact: str, timeout: float = 8.0) -> None:
        self._headers = {"User-Agent": f"JETED-IJMPS/1 (mailto:{contact})", "Accept": "application/json"}
        self._timeout = timeout

    def lookup(self, doi: str) -> dict[str, Any] | None:
        r = httpx.get(
            self.BASE + quote(doi, safe="/"), headers=self._headers, timeout=self._timeout, follow_redirects=False
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()
        msg = r.json().get("message", {})
        title = (msg.get("title") or [""])[0]
        return {"title": title[:300], "type": msg.get("type")}


def check_references(body: str, lookup: ReferenceLookup | None) -> dict[str, Any]:
    """Syntax-check every DOI in the text and, if a lookup is supplied, ask the registry whether it exists."""
    found = extract_dois(body)
    truncated = len(found) > MAX_DOIS
    found = found[:MAX_DOIS]
    items: list[dict[str, Any]] = []
    asked = 0
    for doi, count in found:
        item: dict[str, Any] = {"doi": doi, "occurrences": count, "status": "unchecked", "title": None}
        if lookup is not None and asked < MAX_LOOKUPS:
            asked += 1
            try:
                rec = lookup.lookup(doi)
            except Exception:  # noqa: BLE001 - a failing registry must never fail the editor's request
                item["status"] = "error"
            else:
                item["status"] = "registered" if rec is not None else "not_found"
                item["title"] = rec.get("title") if rec else None
        items.append(item)
    return {
        "dois_found": len(found),
        "truncated": truncated,
        "looked_up": asked,
        "registered": sum(i["status"] == "registered" for i in items),
        "not_found": sum(i["status"] == "not_found" for i in items),
        "errors": sum(i["status"] == "error" for i in items),
        "items": items,
    }
