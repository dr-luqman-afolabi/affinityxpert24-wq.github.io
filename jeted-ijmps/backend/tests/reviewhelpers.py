"""Shared fixtures and helpers for the B4 peer-review tests (import the fixtures into a test module)."""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.policy import get_policy
from app.storage import LocalStorage
from tests.subhelpers import Actor, ToggleScanner, fill_draft

LETTER = "Thank you for your submission. We have carefully considered it and our decision follows below."
COMMENT = "The sampling frame is clear, but the robustness checks in section four need more detail and a table."


@pytest.fixture(scope="module")
def storage(tmp_path_factory: pytest.TempPathFactory) -> LocalStorage:
    return LocalStorage(tmp_path_factory.mktemp("objects"))


@pytest.fixture(scope="module")
def scanner() -> ToggleScanner:
    return ToggleScanner()


@pytest.fixture(scope="module")
def app(app_url: str, storage: LocalStorage, scanner: ToggleScanner) -> Iterator[object]:
    a = create_app(
        Settings(env="test", database_url=app_url, cookie_secure=False),
        dataclasses.replace(get_policy()),
        storage,
        scanner,
    )
    yield a
    a.state.engine.dispose()


@pytest.fixture(autouse=True)
def _scanner_up(scanner: ToggleScanner) -> None:
    scanner.down = False


@pytest.fixture()
def author(app: object, admin: psycopg.Connection) -> Actor:
    return Actor(app, admin, "author")


@pytest.fixture()
def eic(app: object, admin: psycopg.Connection) -> Actor:
    return Actor(app, admin, "eic")


def anon(app: object, port: int = 42000) -> TestClient:
    return TestClient(app, client=("127.0.0.1", port), raise_server_exceptions=False)  # type: ignore[arg-type]


def submit_new(author: Actor, **kw: object) -> str:
    ms = author.new_draft()
    fill_draft(author, ms, **kw)  # type: ignore[arg-type]
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200, r.text
    return ms


def assigned(app: object, admin: psycopg.Connection, author: Actor, eic: Actor, **kw: object) -> tuple[str, Actor]:
    """A submitted, screened manuscript with a handling editor (EDITOR_ASSIGNED)."""
    ms = submit_new(author, **kw)
    r = eic.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True, "similarity": 8})
    assert r.status_code == 200, r.text
    editor = Actor(app, admin, "editor")
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": str(editor.id)})
    assert r.status_code == 200, r.text
    return ms, editor


def make_reviewer(
    app: object,
    admin: psycopg.Connection,
    *,
    name: str | None = None,
    affiliation: str = "Reviewer Polytechnic",
    keywords: list[str] | None = None,
    **profile: Any,
) -> Actor:
    rv = Actor(app, admin, "reviewer")
    admin.execute(
        "UPDATE users SET name = %s, affiliation = %s WHERE id = %s",
        (name or f"Reviewer {uuid.uuid4().hex[:6]}", affiliation, rv.id),
    )
    admin.execute(
        "INSERT INTO reviewer_profiles (user_id, keywords, available, max_active, cooldown_until) VALUES (%s,%s,%s,%s,%s) "
        "ON CONFLICT (user_id) DO UPDATE SET keywords = EXCLUDED.keywords, available = EXCLUDED.available, "
        "max_active = EXCLUDED.max_active, cooldown_until = EXCLUDED.cooldown_until",
        (
            rv.id,
            keywords or ["enterprise", "digital payments"],
            profile.get("available", True),
            profile.get("max_active", 3),
            profile.get("cooldown_until"),
        ),
    )
    return rv


def invite(admin: psycopg.Connection, staff: Actor, ms: str, rv: Actor) -> tuple[str, str]:
    """Invite and return (assignment_id, emailed token)."""
    r = staff.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": str(rv.id)})
    assert r.status_code == 201, r.text
    return str(r.json()["assignment_id"]), token_for(admin, rv)


def token_for(admin: psycopg.Connection, rv: Actor) -> str:
    body = admin.execute(
        "SELECT body FROM email_outbox WHERE to_user_id = %s AND template = 'review_invitation' ORDER BY id DESC LIMIT 1",
        (rv.id,),
    ).fetchone()[0]  # type: ignore[index]
    m = re.search(r"token=([\w\-]+)", body)
    assert m, body
    return m.group(1)


def accept(rv: Actor, token: str) -> Any:
    return rv.post("/reviews/invitations/respond", json={"token": token, "accept": True})


def good_report(**over: Any) -> dict[str, Any]:
    base = {
        "scores": {"originality": 4, "methodology": 3, "significance": 4, "clarity": 5},
        "comments_to_author": COMMENT,
        "comments_to_editor": "CONFIDENTIAL: the second dataset looks reused from a prior paper.",
        "recommendation": "minor",
    }
    return {**base, **over}


def state_of(admin: psycopg.Connection, ms: str) -> str:
    return str(admin.execute("SELECT state::text FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0])  # type: ignore[index]


def in_review(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, n: int = 2
) -> tuple[str, Actor, list[tuple[Actor, str]]]:
    """Through the REAL invitation/acceptance flow to IN_REVIEW with n accepted reviewers: (ms, editor, [(reviewer, assignment_id)])."""
    ms, editor = assigned(app, admin, author, eic)
    out: list[tuple[Actor, str]] = []
    pending = [make_reviewer(app, admin) for _ in range(n)]
    tokens = [invite(admin, editor, ms, rv) for rv in pending]
    for rv, (aid, tok) in zip(pending, tokens, strict=True):
        r = accept(rv, tok)
        assert r.status_code == 200, r.text
        out.append((rv, aid))
    assert state_of(admin, ms) == "IN_REVIEW"
    return ms, editor, out
