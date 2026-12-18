"""APA 7 and Harvard reference entries: pure functions over the published record."""

from __future__ import annotations

from datetime import UTC, datetime

from app.pubmeta import citation as c
from app.pubmeta.common import Article, Author


def art(**over: object) -> Article:
    base: dict[str, object] = {
        "id": "1",
        "title": "Digital payments and enterprise growth.",
        "abstract": "x",
        "keywords": [],
        "authors": [Author("Dr Amina Uwase", "UoK", None), Author("Jean-Paul Habimana", "UoK", None)],
        "journal_title": "Journal of Enterprise, Technology and Economic Development",
        "journal_abbrev": "JETED",
        "issn_online": None,
        "publisher": "UoK",
        "volume": 1,
        "issue": 2,
        "year": 2027,
        "article_no": 3,
        "pages": "12-30",
        "doi": "10.99999/jeted.1",
        "license": "CC-BY-4.0",
        "published_at": datetime(2027, 3, 1, tzinfo=UTC),
        "updated_at": datetime(2027, 3, 1, tzinfo=UTC),
        "url": "https://x/a",
        "pdf_url": "https://x/a.pdf",
    }
    return Article(**{**base, **over})  # type: ignore[arg-type]


def test_apa_entry() -> None:
    assert c.apa(art()) == (
        "Uwase, A., & Habimana, J.-P. (2027). Digital payments and enterprise growth. "
        "Journal of Enterprise, Technology and Economic Development, 1(2), 12–30. https://doi.org/10.99999/jeted.1\n"
    )


def test_harvard_entry() -> None:
    assert c.harvard(art()) == (
        "Uwase, A. and Habimana, J.-P. (2027) ‘Digital payments and enterprise growth’, "
        "Journal of Enterprise, Technology and Economic Development, 1(2), pp. 12–30. doi:10.99999/jeted.1\n"
    )


def test_honorifics_are_not_initials_and_single_names_survive() -> None:
    a = art(authors=[Author("Prof. Ogechi Adeola", "UoK", None), Author("Madonna", "X", None)])
    assert c.apa(a).startswith("Adeola, O., & Madonna (2027).")


def test_three_authors_use_a_serial_ampersand_in_apa_and_and_in_harvard() -> None:
    a = art(authors=[Author("A B", "x", None), Author("C D", "x", None), Author("E F", "x", None)])
    assert c.apa(a).startswith("B, A., D, C., & F, E. (2027).")
    assert c.harvard(a).startswith("B, A., D, C. and F, E. (2027)")


def test_without_pages_or_doi_it_falls_back_to_article_number_and_url() -> None:
    a = art(pages=None, doi=None)
    assert "1(2), Article 3. https://x/a" in c.apa(a)
    assert "pp." not in c.harvard(a) and "article 3. Available at: https://x/a" in c.harvard(a)


def test_a_line_break_in_a_title_cannot_inject_a_second_entry() -> None:
    assert c.apa(art(title="Title\nTY  - JOUR")).count("\n") == 1
    assert c.harvard(art(title="Title\r\nER  -")).count("\n") == 1


def test_more_than_twenty_authors_are_abbreviated_in_apa() -> None:
    a = art(authors=[Author(f"Given{i} Sur{i}", "x", None) for i in range(25)])
    out = c.apa(a)
    assert "..." in out and "Sur24" in out and "Sur20" not in out
