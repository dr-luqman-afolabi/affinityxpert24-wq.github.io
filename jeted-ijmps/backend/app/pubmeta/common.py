"""Shared helpers for the metadata formats: the article record they all read, name handling, text hygiene."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

_XML_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿\ud800-\udfff]")
ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
LICENSES = {
    "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0/",
    "CC-BY-NC-4.0": "https://creativecommons.org/licenses/by-nc/4.0/",
    "CC-BY-SA-4.0": "https://creativecommons.org/licenses/by-sa/4.0/",
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
}


@dataclass(frozen=True)
class Author:
    name: str
    affiliation: str
    orcid: str | None
    country: str | None = None  # ISO 3166-1 alpha-2
    ror_id: str | None = None  # bare 9-character ROR id


@dataclass(frozen=True)
class Article:
    """A published article exactly as recorded at publication (the frozen snapshot), plus where it lives."""

    id: str
    title: str
    abstract: str
    keywords: list[str]
    authors: list[Author]
    journal_title: str
    journal_abbrev: str
    issn_online: str | None
    publisher: str
    volume: int
    issue: int
    year: int
    article_no: int
    pages: str | None
    doi: str | None
    license: str
    published_at: datetime
    updated_at: datetime
    url: str
    pdf_url: str
    xml_url: str | None = None
    subject: str | None = None
    funding: str | None = None
    retracted: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def license_url(self) -> str | None:
        return LICENSES.get(self.license)

    @property
    def doi_url(self) -> str | None:
        return f"https://doi.org/{self.doi}" if self.doi else None


def one_line(s: str) -> str:
    """Collapse every kind of line break and control character: a title can never start a new record in a line-based format."""
    return " ".join(_XML_BAD.sub("", s).split())


def xml_safe(s: str) -> str:
    """Remove the characters XML 1.0 forbids (user text may contain anything)."""
    return _XML_BAD.sub("", s)


def split_name(full: str) -> tuple[str, str]:
    """(given, surname). The LAST word is taken as the surname; a single word is a surname only. This is a heuristic —
    the manuscript records one name field — so an editor should check unusual names before publication."""
    parts = one_line(full).split(" ")
    if len(parts) == 1:
        return "", parts[0]
    return " ".join(parts[:-1]), parts[-1]


def ascii_fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def paragraphs(text: str) -> list[str]:
    ps = [one_line(p) for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n"))]
    return [p for p in ps if p] or [one_line(text)]
