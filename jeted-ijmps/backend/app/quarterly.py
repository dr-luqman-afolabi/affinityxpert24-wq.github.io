"""Quarterly report for the Editor-in-Chief, and a stricter copy for University management.

Everything is worked out from records this system already holds. Nothing is fetched from Crossref, an index or any other service,
and a figure the system cannot produce is reported as "no data", "not connected" or listed under "not measured", never as zero.

The measure names, units and definitions come from ``policy.json`` (``quarterly``), generated from the prototype, so the live
report and the prototype use the same words.

Audiences
* ``editor``: exact figures, small ones included. Counts and rates only: no title, author name or reviewer name.
* ``management``: the public-statistics rule from :mod:`app.statsafe`. A count below 5 (0 included) is withheld, and so is any
  rate or median that rests on a count below 5. The free-text "next action" and "owner" of the indexing tracker are left out,
  because they can hold names.

Quarters are calendar quarters in UTC.
"""

from __future__ import annotations

import html
import math
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from app import indexing, publication
from app.config import Settings
from app.policy import Policy
from app.statsafe import K

AUDIENCES = ("editor", "management")
MEASURED, NO_DATA, WITHHELD, NOT_CONNECTED = "measured", "no_data", "withheld", "not_connected"


def bounds(year: int, quarter: int) -> tuple[datetime, datetime]:
    """First instant of the quarter, and first instant of the next one."""
    start = datetime(year, 3 * quarter - 2, 1, tzinfo=UTC)
    end = datetime(year + 1, 1, 1, tzinfo=UTC) if quarter == 4 else datetime(year, 3 * quarter + 1, 1, tzinfo=UTC)
    return start, end


def quarter_of(when: datetime) -> tuple[int, int]:
    return when.year, (when.month - 1) // 3 + 1


def _share(num: int, den: int) -> float | None:
    return num / den if den else None


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _display(unit: str, value: float | None) -> str:
    if value is None:
        return ""
    if unit == "count":
        return str(int(value))
    if unit == "percent":
        return f"{math.floor(value * 100 + 0.5)}%"
    if unit == "percent_change":
        pct = math.floor(value * 100 + 0.5)
        return f"{'+' if pct > 0 else ''}{pct}%"
    return f"{value:.1f} days"


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").lower() + "%"


def _days(conn: Connection, sql: str, args: dict[str, Any]) -> list[float]:
    return [float(r[0]) for r in conn.execute(text(sql), args) if r[0] is not None]


def _values(
    conn: Connection,
    settings: Settings,
    policy: Policy,
    journal: Any,
    year: int,
    quarter: int,
) -> dict[str, tuple[float | None, list[int] | None]]:
    """Every measure as (value, the counts it rests on). ``None`` counts mean there is no small-cell risk to guard against."""
    jid = journal.id
    frm, to = bounds(year, quarter)
    py, pq = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
    pfrom, pto = bounds(py, pq)
    ytd_from = datetime(year, 1, 1, tzinfo=UTC)
    pub = publication.publication_settings(journal)
    cfg = indexing._cfg(journal)

    def received(a: datetime, b: datetime) -> tuple[int, int]:
        r = conn.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM manuscript_authors a "
                "WHERE a.manuscript_id = m.id AND lower(a.affiliation) LIKE :pub ESCAPE '\\')) "
                "FROM manuscripts m WHERE m.journal_id = :j AND m.state <> 'DRAFT' AND m.received_at >= :f AND m.received_at < :t"
            ),
            {"j": jid, "f": a, "t": b, "pub": _like(pub["publisher"])},
        ).one()
        return int(r[0]), int(r[1])

    rec, outside = received(frm, to)
    prev, _ = received(pfrom, pto)

    dec = conn.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE d.automatic), count(*) FILTER (WHERE d.type = 'accept'), "
            "count(*) FILTER (WHERE d.type IN ('reject', 'desk_reject')) "
            "FROM editorial_decisions d JOIN manuscripts m ON m.id = d.manuscript_id "
            "WHERE m.journal_id = :j AND d.decided_at >= :f AND d.decided_at < :t"
        ),
        {"j": jid, "f": frm, "t": to},
    ).one()
    decisions, auto, accepts, rejects = (int(x) for x in dec)

    screened = _days(
        conn,
        "SELECT extract(epoch FROM (s - received_at)) / 86400 FROM ("
        "SELECT m.received_at, least((SELECT min(t.at) FROM timeline_events t WHERE t.manuscript_id = m.id AND t.to_state = 'EDITOR_ASSIGNED'), "
        "(SELECT min(d.decided_at) FROM editorial_decisions d WHERE d.manuscript_id = m.id AND d.type = 'desk_reject')) AS s "
        "FROM manuscripts m WHERE m.journal_id = :j AND m.received_at IS NOT NULL) x WHERE s >= :f AND s < :t",
        {"j": jid, "f": frm, "t": to},
    )
    first_decision = _days(
        conn,
        "SELECT extract(epoch FROM (min(d.decided_at) - m.received_at)) / 86400 FROM manuscripts m "
        "JOIN editorial_decisions d ON d.manuscript_id = m.id WHERE m.journal_id = :j AND m.received_at IS NOT NULL "
        "GROUP BY m.id, m.received_at HAVING min(d.decided_at) >= :f AND min(d.decided_at) < :t",
        {"j": jid, "f": frm, "t": to},
    )
    to_publication = _days(
        conn,
        "SELECT extract(epoch FROM (a.published_at - (SELECT max(d.decided_at) FROM editorial_decisions d "
        "WHERE d.manuscript_id = a.manuscript_id AND d.type = 'accept'))) / 86400 FROM articles a "
        "WHERE a.journal_id = :j AND a.published_at >= :f AND a.published_at < :t",
        {"j": jid, "f": frm, "t": to},
    )

    rv = conn.execute(
        text(
            "SELECT count(*) FILTER (WHERE r.responded_at >= :f AND r.responded_at < :t AND r.status IN ('accepted', 'submitted')), "
            "count(*) FILTER (WHERE r.responded_at >= :f AND r.responded_at < :t AND r.status = 'declined'), "
            "count(*) FILTER (WHERE r.submitted_at >= :f AND r.submitted_at < :t), "
            "count(*) FILTER (WHERE r.submitted_at >= :f AND r.submitted_at < :t AND r.due_at IS NOT NULL AND r.submitted_at <= r.due_at), "
            "count(*) FILTER (WHERE r.submitted_at >= :f AND r.submitted_at < :t AND r.due_at IS NOT NULL AND r.submitted_at > r.due_at) "
            "FROM review_assignments r JOIN manuscripts m ON m.id = r.manuscript_id WHERE m.journal_id = :j"
        ),
        {"j": jid, "f": frm, "t": to},
    ).one()
    r_acc, r_dec, r_sub, r_on, r_late = (int(x) for x in rv)

    every = publication.load_articles(conn, settings, jid, limit=100000)
    arts = [a for a in every if frm <= a.published_at < to]
    ytd = [a for a in every if ytd_from <= a.published_at < to]

    def is_research(a: Any) -> bool:
        return policy.article_types.get(str(a.extra.get("article_type")), False)

    research, research_ytd = sum(1 for a in arts if is_research(a)), sum(1 for a in ytd if is_research(a))
    authors = [x for a in arts for x in a.authors]
    with_country = [x.country for x in authors if x.country]
    home = policy.home_country
    complete = sum(
        1 for a in arts if len(a.abstract) >= 50 and len(a.keywords) >= 3 and all(x.affiliation for x in a.authors)
    )
    issues = conn.execute(
        text(
            "SELECT count(*) FROM issues WHERE journal_id = :j AND status = 'published' AND published_at >= :f AND published_at < :t"
        ),
        {"j": jid, "f": frm, "t": to},
    ).scalar_one()
    deposited = conn.execute(
        text(
            "SELECT count(DISTINCT a.id) FROM articles a JOIN doi_deposits d ON d.article_id = a.id "
            "WHERE a.journal_id = :j AND a.published_at >= :f AND a.published_at < :t AND d.status = 'succeeded'"
        ),
        {"j": jid, "f": frm, "t": to},
    ).scalar_one()
    retracted = conn.execute(
        text("SELECT count(*) FROM articles WHERE journal_id = :j AND retracted_at >= :f AND retracted_at < :t"),
        {"j": jid, "f": frm, "t": to},
    ).scalar_one()
    countries = {(b.get("country") or "").strip().lower() for b in (cfg.get("board") or [])} - {""}
    n = len(arts)
    abroad = sum(1 for c in with_country if c != home)
    return {
        "submissions_received": (rec, [rec]),
        "submissions_change": ((rec - prev) / prev if prev else None, [rec, prev]),
        "outside_institution_share": (_share(outside, rec), [outside, rec - outside]),
        "decisions_made": (decisions, [decisions]),
        "automatic_decision_share": (_share(auto, decisions), [auto, decisions - auto]),
        "acceptance_rate": (_share(accepts, accepts + rejects), [accepts, rejects]),
        "days_to_screening": (_median(screened), [len(screened)]),
        "days_to_first_decision": (_median(first_decision), [len(first_decision)]),
        "days_acceptance_to_publication": (_median(to_publication), [len(to_publication)]),
        "reviewer_acceptance_rate": (_share(r_acc, r_acc + r_dec), [r_acc, r_dec]),
        "reviews_submitted": (r_sub, [r_sub]),
        "reviews_on_time_share": (_share(r_on, r_on + r_late), [r_on, r_late]),
        "articles_published": (n, [n]),
        "research_articles_published": (research, [research]),
        "research_articles_year_to_date": (research_ytd, [research_ytd]),
        "issues_published": (int(issues), [int(issues)]),
        "author_countries": (len(set(with_country)) or None, [len(with_country)]),
        "international_author_share": (
            _share(abroad, len(with_country)),
            [abroad, len(with_country) - abroad],
        ),
        "orcid_share": (
            _share(sum(1 for x in authors if x.orcid), len(authors)),
            [sum(1 for x in authors if x.orcid), sum(1 for x in authors if not x.orcid)],
        ),
        "ror_share": (
            _share(sum(1 for x in authors if x.ror_id), len(authors)),
            [sum(1 for x in authors if x.ror_id), sum(1 for x in authors if not x.ror_id)],
        ),
        "board_countries": (len(countries) or None, None),
        "doi_deposit_success_share": (_share(int(deposited), n), [int(deposited), n - int(deposited)]),
        "metadata_complete_share": (_share(complete, n), [complete, n - complete]),
        "retractions": (int(retracted), [int(retracted)]),
    }


def report(
    conn: Connection,
    settings: Settings,
    policy: Policy,
    journal: Any,
    year: int,
    quarter: int,
    audience: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    mgmt = audience == "management"
    frm, to = bounds(year, quarter)
    vals = _values(conn, settings, policy, journal, year, quarter)
    pub = publication.publication_settings(journal)
    not_connected = (
        {} if pub["doi_prefix"] else {"doi_deposit_success_share": "No DOI prefix is set, so nothing is deposited."}
    )
    spec: dict[str, Any] = policy.raw["quarterly"]  # type: ignore[assignment]
    sections = []
    for s in spec["sections"]:
        rows = []
        for k in s["kpis"]:
            base = {"key": k["key"], "label": k["label"], "unit": k["unit"], "def": k["def"]}
            value, counts = vals[k["key"]]
            if k["key"] in not_connected:
                rows.append(
                    {
                        **base,
                        "status": NOT_CONNECTED,
                        "value": None,
                        "display": "not connected",
                        "note": not_connected[k["key"]],
                    }
                )
            elif mgmt and counts is not None and any(c < K for c in counts):
                rows.append(
                    {
                        **base,
                        "status": WITHHELD,
                        "value": None,
                        "display": "withheld (fewer than 5 behind it)",
                        "note": "",
                    }
                )
            elif value is None:
                rows.append({**base, "status": NO_DATA, "value": None, "display": "no data this quarter", "note": ""})
            else:
                rows.append(
                    {**base, "status": MEASURED, "value": value, "display": _display(k["unit"], value), "note": ""}
                )
        sections.append({"id": s["id"], "title": s["title"], "kpis": rows})
    ix = [
        {
            "id": x["id"],
            "name": x["name"],
            "status": x["status"],
            "verdict": x["verdict"],
            "deadline": x["deadline"],
            "overdue": x["overdue"],
            "action": None if mgmt else x["action"],
            "owner": None if mgmt else x["owner"],
        }
        for x in indexing.report(conn, settings, policy, journal, now)["indexes"]
    ]
    note = (
        "This copy is for University management. It holds counts and rates only: nothing about a manuscript, an author or a "
        "reviewer, and no figure resting on fewer than 5 cases."
        if mgmt
        else "This copy is for the Editor-in-Chief. It holds counts and rates only, no titles, author names or reviewer names, "
        "but small figures are shown exactly."
    )
    return {
        "period": {"year": year, "quarter": quarter, "label": f"{year} Q{quarter}", "from": frm, "to": to},
        "audience": audience,
        "generated_at": now,
        "sections": sections,
        "indexing": ix,
        "not_measured": spec["notMeasured"],
        "note": note,
    }


_CSS = (
    "body{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1b2430}"
    "h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem;border-bottom:1px solid #ccd3dc}"
    "table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccd3dc;padding:.35rem .5rem;text-align:left;vertical-align:top}"
    "th{background:#eef1f5}small,.muted{color:#4b5563}"
)
STATUS_WORDS = {MEASURED: "Measured", NO_DATA: "No data", WITHHELD: "Withheld", NOT_CONNECTED: "Not connected"}
CSP = "default-src 'none'; style-src 'unsafe-inline'"


def render_html(rep: dict[str, Any], journal_name: str, status_names: dict[str, str]) -> str:
    """A standalone, printable copy. Everything is escaped; no script, no image, no outside request."""
    e = html.escape
    p = rep["period"]
    parts = [
        (
            f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{e(journal_name)} quarterly report {e(p["label"])}</title>'
            f"<style>{_CSS}</style></head><body>"
        ),
        f"<h1>{e(journal_name)}: quarterly report, {e(p['label'])}</h1>",
        f"<p>{e(rep['note'])}</p>",
        (
            f'<p class="muted">Period: {p["from"]:%d %b %Y} to {(p["to"] - timedelta(days=1)):%d %b %Y} (UTC dates). '
            f"Prepared {rep['generated_at']:%d %b %Y %H:%M} UTC. Figures come from this system's own records; nothing is fetched "
            "from Crossref, an index or any other service.</p>"
        ),
    ]
    for s in rep["sections"]:
        parts.append(
            f"<h2>{e(s['title'])}</h2><table><thead><tr><th>Measure</th><th>This quarter</th><th>Status</th></tr></thead><tbody>"
        )
        for k in s["kpis"]:
            note = f"<br><small>{e(k['note'])}</small>" if k["note"] else ""
            parts.append(
                f"<tr><td>{e(k['label'])}<br><small>{e(k['def'])}</small></td><td>{e(k['display'])}{note}</td>"
                f"<td>{e(STATUS_WORDS[k['status']])}</td></tr>"
            )
        parts.append("</tbody></table>")
    parts.append(
        "<h2>Indexing status</h2><table><thead><tr><th>Service</th><th>Tracker status</th><th>Deadline</th><th>Next action</th><th>Owner</th></tr></thead><tbody>"
    )
    for x in rep["indexing"]:
        dl = (e(x["deadline"]) + (" (overdue)" if x["overdue"] else "")) if x["deadline"] else "none set"
        act = "not shown in this copy" if x["action"] is None else e(x["action"] or "none recorded")
        own = "not shown in this copy" if x["owner"] is None else e(x["owner"] or "none recorded")
        parts.append(
            f"<tr><td>{e(x['name'])}</td><td>{e(status_names.get(x['status'], x['status']))}</td><td>{dl}</td><td>{act}</td><td>{own}</td></tr>"
        )
    parts.append("</tbody></table><h2>What this report does not measure</h2><ul>")
    parts.extend(f"<li><strong>{e(n['label'])}.</strong> {e(n['why'])}</li>" for n in rep["not_measured"])
    parts.append("</ul></body></html>")
    return "".join(parts)
