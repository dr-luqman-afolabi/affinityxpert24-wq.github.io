"""Quarterly report (Editor-in-Chief and admin). Read-only; it contacts no outside service."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import Connection

from app import alerts, publication, quarterly
from app.config import Settings
from app.deps import Ctx, get_conn, get_policy_dep, get_settings_dep, require
from app.errors import Problem
from app.policy import Policy

router = APIRouter(tags=["reports"])
Conn = Annotated[Connection, Depends(get_conn)]
Audience = Literal["editor", "management"]


def _period(year: int | None, quarter: int | None, now: datetime) -> tuple[int, int]:
    cy, cq = quarterly.quarter_of(now)
    if year is None and quarter is None:
        return cy, cq
    if year is None or quarter is None:
        raise Problem(
            422, "period_incomplete", "Give both the year and the quarter, or neither for the current quarter."
        )
    if (year, quarter) > (cy, cq):
        raise Problem(422, "quarter_in_future", "That quarter has not started yet.")
    return year, quarter


@router.get("/admin/reports/quarterly")
def get_quarterly(
    conn: Conn,
    year: Annotated[int | None, Query(ge=2000, le=2200)] = None,
    quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    audience: Audience = "editor",
    ctx: Ctx = Depends(require("analytics")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    y, q = _period(year, quarter, now)
    return quarterly.report(conn, settings, policy, publication.journal_row(conn, ctx.journal.id), y, q, audience, now)


@router.get("/admin/reports/quarterly/html", response_class=HTMLResponse)
def get_quarterly_html(
    conn: Conn,
    year: Annotated[int | None, Query(ge=2000, le=2200)] = None,
    quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    audience: Audience = "editor",
    ctx: Ctx = Depends(require("analytics")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> HTMLResponse:
    now = datetime.now(UTC)
    y, q = _period(year, quarter, now)
    journal = publication.journal_row(conn, ctx.journal.id)
    rep = quarterly.report(conn, settings, policy, journal, y, q, audience, now)
    names: dict[str, str] = dict(policy.raw["indexing_status"])  # type: ignore[call-overload]
    body = quarterly.render_html(rep, publication.publication_settings(journal)["journal_title"], names)
    return HTMLResponse(
        body,
        headers={
            "Content-Security-Policy": quarterly.CSP,
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="quarterly-report-{y}-Q{q}-{audience}.html"',
        },
    )


@router.get("/admin/alerts")
def get_alerts(
    conn: Conn,
    ctx: Ctx = Depends(require("analytics")),
    policy: Policy = Depends(get_policy_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    open_alerts = alerts.current(conn, settings, policy, publication.journal_row(conn, ctx.journal.id), now)
    return {"generated_at": now, "counts": alerts.counts(open_alerts), "alerts": open_alerts}
