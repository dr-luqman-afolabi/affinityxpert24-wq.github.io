"""The public article page for people and crawlers: Google Scholar (Highwire) `citation_*` tags, Dublin Core, canonical link.

Every value is HTML-escaped (title, names and abstract are author-supplied). The page has no script and loads nothing."""

from __future__ import annotations

from html import escape

from app.policy import get_policy
from app.pubmeta.common import ORCID_RE, Article, one_line, split_name

CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def _meta(name: str, content: str) -> str:
    return f'<meta name="{escape(name, quote=True)}" content="{escape(one_line(content), quote=True)}">'


def scholar_tags(a: Article) -> list[tuple[str, str]]:
    tags: list[tuple[str, str]] = [("citation_title", a.title)]
    for au in a.authors:
        g, sn = split_name(au.name)
        tags.append(("citation_author", f"{sn}, {g}" if g else sn))
        if au.affiliation:
            tags.append(("citation_author_institution", au.affiliation))
        if au.orcid and ORCID_RE.fullmatch(au.orcid):
            tags.append(("citation_author_orcid", f"https://orcid.org/{au.orcid}"))
    tags += [
        ("citation_publication_date", f"{a.published_at:%Y/%m/%d}"),
        ("citation_journal_title", a.journal_title),
        ("citation_volume", str(a.volume)),
        ("citation_issue", str(a.issue)),
    ]
    if a.journal_abbrev:
        tags.append(("citation_journal_abbrev", a.journal_abbrev))
    if a.issn_online:
        tags.append(("citation_issn", a.issn_online))
    if a.pages:
        first, _, last = a.pages.partition("-")
        tags.append(("citation_firstpage", first))
        if last:
            tags.append(("citation_lastpage", last))
    if a.doi:
        tags.append(("citation_doi", a.doi))
    tags += [
        ("citation_abstract_html_url", a.url),
        ("citation_pdf_url", a.pdf_url),
        ("citation_language", "en"),
        ("citation_publisher", a.publisher),
    ]
    if a.keywords:
        tags.append(("citation_keywords", "; ".join(a.keywords)))
    return tags


def dublin_core(a: Article) -> list[tuple[str, str]]:
    tags = [("DC.Title", a.title)] + [("DC.Creator", x.name) for x in a.authors]
    tags += [("DC.Date", f"{a.published_at:%Y-%m-%d}"), ("DC.Type", "Text"), ("DC.Format", "application/pdf")]
    tags += [("DC.Identifier", a.doi_url or a.url), ("DC.Language", "en"), ("DC.Publisher", a.publisher)]
    tags += [("DC.Subject", k) for k in a.keywords]
    if a.license_url:
        tags.append(("DC.Rights", a.license_url))
    return tags


def page(a: Article) -> str:
    head = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{escape(one_line(a.title))} | {escape(one_line(a.journal_title))}</title>",
        f'<link rel="canonical" href="{escape(a.url, quote=True)}">',
        '<meta name="robots" content="index, follow">',
    ]
    head += [_meta(n, c) for n, c in scholar_tags(a) + dublin_core(a)]
    authors = "".join(
        f"<li>{escape(one_line(x.name))}"
        + (f', <span class="aff">{escape(one_line(x.affiliation))}</span>' if x.affiliation else "")
        + "</li>"
        for x in a.authors
    )
    abstract = "".join(f"<p>{escape(p)}</p>" for p in (one_line(s) for s in a.abstract.split("\n\n")) if p)
    doi = (
        f'<dt>DOI</dt><dd><a href="{escape(a.doi_url or "", quote=True)}">{escape(a.doi or "")}</a></dd>'
        if a.doi
        else ""
    )
    lic = f"<dt>Licence</dt><dd>{escape(a.license)}</dd>"
    kind = next((t for t in get_policy().raw["article_types"] if t["key"] == a.extra.get("article_type")), None)  # type: ignore[attr-defined]
    kind_row = (
        f"<dt>Article type</dt><dd>{escape(kind['name'])}{'' if kind['research'] else ' (not research content)'}</dd>"
        if kind
        else ""
    )
    dates = "".join(
        f"<dt>{label}</dt><dd>{str(v)[:10]}</dd>"
        for label, v in (
            ("Received", a.extra.get("received_at")),
            ("Revised", a.extra.get("revised_at")),
            ("Accepted", a.extra.get("accepted_at")),
        )
        if v
    )
    retr = '<p class="retracted"><strong>This article has been retracted.</strong></p>' if a.retracted else ""
    keywords = ", ".join(escape(one_line(k)) for k in a.keywords)
    return (
        '<!doctype html>\n<html lang="en"><head>'
        + "\n".join(head)
        + "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem}"
        "dt{font-weight:600}dd{margin:0 0 .5rem}.aff{color:#555}</style></head><body>"
        f"<p>{escape(one_line(a.journal_title))} · Vol. {a.volume}, No. {a.issue} ({a.year})</p>"
        f"<h1>{escape(one_line(a.title))}</h1>{retr}<ul>{authors}</ul><h2>Abstract</h2>{abstract}"
        f"<p><strong>Keywords:</strong> {keywords}</p>"
        f"<dl>{kind_row}{dates}<dt>Published</dt><dd>{a.published_at:%Y-%m-%d}</dd>{doi}{lic}</dl>"
        f'<p><a href="{escape(a.pdf_url, quote=True)}">Download PDF</a></p></body></html>'
    )
