"""B2 exit criterion: 50 concurrent submissions receive unique, contiguous tracking numbers. Needs PostgreSQL 16.

Own module => own database, so the sequence starts at 1 and "contiguous" is checkable exactly.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from app.config import Settings
from app.main import create_app
from app.scan import DevEicarScanner
from app.storage import LocalStorage
from tests.docfiles import make_docx
from tests.subhelpers import Actor, fill_draft

N = 50


@pytest.fixture(scope="module")
def app(app_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[object]:
    settings = Settings(env="test", database_url=app_url, cookie_secure=False)
    a = create_app(settings, storage=LocalStorage(tmp_path_factory.mktemp("obj")), scanner=DevEicarScanner())
    yield a
    a.state.engine.dispose()


def test_fifty_concurrent_submissions_get_unique_contiguous_numbers(app: object, admin: psycopg.Connection) -> None:
    prepared: list[tuple[Actor, str]] = []
    for i in range(N):
        a = Actor(app, admin, "author", port=42000 + i)
        ms = a.new_draft()
        fill_draft(a, ms, docx=make_docx(body=f"Paper number {i} about enterprise development."))
        prepared.append((a, ms))
    gate = threading.Barrier(N)

    def go(item: tuple[Actor, str]) -> tuple[int, str | None]:
        a, ms = item
        gate.wait(timeout=30)  # release all 50 at the same instant
        r = a.post(f"/manuscripts/{ms}/submit")
        return r.status_code, (r.json().get("tracking_no") if r.status_code == 200 else r.text)

    with ThreadPoolExecutor(max_workers=N) as ex:
        results = list(ex.map(go, prepared))
    assert [s for s, _ in results] == [200] * N, results
    numbers = sorted(int(re.fullmatch(r"JETED-\d{4}-(\d{5})", str(t)).group(1)) for _, t in results)  # type: ignore[union-attr]
    assert numbers == list(range(1, N + 1)), "numbers must be unique and gap-free"
    db = admin.execute(
        "SELECT count(DISTINCT tracking_no), count(*) FROM manuscripts WHERE tracking_no IS NOT NULL"
    ).fetchone()
    assert db == (N, N)
    # every one of them also completed the automatic technical check
    states = admin.execute(
        "SELECT state::text, count(*) FROM manuscripts WHERE tracking_no IS NOT NULL GROUP BY 1"
    ).fetchall()
    assert states == [("EDITORIAL_SCREENING", N)]


def test_double_submit_race_yields_one_number(app: object, admin: psycopg.Connection) -> None:
    a = Actor(app, admin, "author", port=42500)
    ms = a.new_draft()
    fill_draft(a, ms)
    gate = threading.Barrier(2)

    def go(_: int) -> int:
        gate.wait(timeout=10)
        return int(a.post(f"/manuscripts/{ms}/submit").status_code)

    with ThreadPoolExecutor(max_workers=2) as ex:
        codes = sorted(ex.map(go, range(2)))
    assert codes == [200, 409]  # exactly one wins; the loser is refused, not given a second number
    assert (
        admin.execute("SELECT count(*) FROM manuscripts WHERE id = %s AND tracking_no IS NOT NULL", (ms,)).fetchone()[0]
        == 1
    )
