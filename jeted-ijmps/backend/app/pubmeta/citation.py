"""Citation export (BibTeX, RIS, APA 7, Harvard). Every field is flattened to one line so text can never inject a record.

APA and Harvard are plain text for pasting. Names come from a single recorded name field, so initials follow the same
last-word-is-the-surname heuristic as the other formats; titles are printed as recorded (no automatic case changes)."""

from __future__ import annotations

import re

from app.pubmeta.common import Article, ascii_fold, one_line, split_name

_BIB_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "%": r"\%",
    "&": r"\&",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "^": r"\^{}",
    "~": r"\~{}",
}


def _bib(s: str) -> str:
    return "".join(_BIB_ESCAPES.get(c, c) for c in one_line(s))


def cite_key(a: Article) -> str:
    _, sn = split_name(a.authors[0].name)
    base = re.sub(r"[^A-Za-z0-9]", "", ascii_fold(sn)) or "article"
    return f"{base}{a.year}-{a.volume}-{a.issue}-{a.article_no}"


def bibtex(a: Article) -> str:
    authors = " and ".join(
        f"{_bib(sn)}, {_bib(g)}" if g else _bib(sn) for g, sn in (split_name(x.name) for x in a.authors)
    )
    rows = [
        ("author", authors),
        ("title", _bib(a.title)),
        ("journal", _bib(a.journal_title)),
        ("year", str(a.published_at.year)),
        ("volume", str(a.volume)),
        ("number", str(a.issue)),
    ]
    if a.pages:
        rows.append(("pages", a.pages.replace("-", "--")))
    if a.doi:
        rows.append(("doi", _bib(a.doi)))
    rows += [("url", _bib(a.url)), ("publisher", _bib(a.publisher))]
    if a.keywords:
        rows.append(("keywords", _bib(", ".join(a.keywords))))
    body = ",\n".join(f"  {k:<9} = {{{v}}}" for k, v in rows)
    return f"@article{{{cite_key(a)},\n{body}\n}}\n"


def ris(a: Article) -> str:
    out = ["TY  - JOUR"]
    out += [f"AU  - {_ris_author(x.name)}" for x in a.authors]
    out += [f"TI  - {one_line(a.title)}", f"JO  - {one_line(a.journal_title)}", f"PY  - {a.published_at.year}"]
    out += [f"DA  - {a.published_at:%Y/%m/%d}", f"VL  - {a.volume}", f"IS  - {a.issue}"]
    if a.pages:
        first, _, last = a.pages.partition("-")
        out.append(f"SP  - {first}")
        if last:
            out.append(f"EP  - {last}")
    if a.doi:
        out.append(f"DO  - {one_line(a.doi)}")
    out += [f"UR  - {one_line(a.url)}", f"PB  - {one_line(a.publisher)}"]
    out += [f"KW  - {one_line(k)}" for k in a.keywords]
    out += [f"AB  - {one_line(a.abstract)}", "ER  - "]
    return "\r\n".join(out) + "\r\n"


def _ris_author(name: str) -> str:
    g, sn = split_name(name)
    return f"{sn}, {g}" if g else sn


_HONORIFICS = {"dr", "prof", "professor", "mr", "mrs", "ms", "miss", "mx", "sir", "eng", "rev"}


def _initials(given: str) -> str:
    out = []
    for word in one_line(given).split(" "):
        if not word or word.lower().strip(".") in _HONORIFICS:
            continue
        out.append("-".join(f"{p[0].upper()}." for p in word.split("-") if p))
    return " ".join(out)


def _author_parts(a: Article) -> list[tuple[str, str]]:
    return [(sn, _initials(g)) for g, sn in (split_name(x.name) for x in a.authors)]


def _page_range(pages: str | None) -> str:
    return pages.replace("-", "\u2013") if pages else ""


def apa(a: Article) -> str:
    """APA 7th edition reference-list entry."""
    names = [f"{sn}, {ini}".rstrip(", ") for sn, ini in _author_parts(a)]
    if len(names) > 20:
        names = [*names[:19], "...", names[-1]]
        who = ", ".join(names)
    elif len(names) > 1:
        who = ", ".join(names[:-1]) + ", & " + names[-1]
    else:
        who = names[0]
    title = one_line(a.title).rstrip(".")
    vol = f"{a.volume}({a.issue})"
    tail = f", {_page_range(a.pages)}" if a.pages else f", Article {a.article_no}"
    link = f" https://doi.org/{one_line(a.doi)}" if a.doi else f" {one_line(a.url)}"
    return f"{who} ({a.published_at.year}). {title}. {one_line(a.journal_title)}, {vol}{tail}.{link}\n"


def harvard(a: Article) -> str:
    """Harvard (author-date) reference-list entry, in the style used by most UK and African universities."""
    names = [f"{sn}, {ini}".rstrip(", ") for sn, ini in _author_parts(a)]
    who = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    title = one_line(a.title).rstrip(".")
    pages = f", pp. {_page_range(a.pages)}" if a.pages else f", article {a.article_no}"
    link = f"doi:{one_line(a.doi)}" if a.doi else f"Available at: {one_line(a.url)}"
    return f"{who} ({a.published_at.year}) \u2018{title}\u2019, {one_line(a.journal_title)}, {a.volume}({a.issue}){pages}. {link}\n"
