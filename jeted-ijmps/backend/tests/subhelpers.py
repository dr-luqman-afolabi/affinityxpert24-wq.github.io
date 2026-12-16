"""Helpers for submission API tests: acting users, a toggleable scanner, and a fully prepared draft."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import psycopg
from fastapi.testclient import TestClient

from app.policy import get_policy
from app.scan import DevEicarScanner, ScanResult
from tests.docfiles import make_docx
from tests.helpers import direct_session, make_account


class ToggleScanner:
    """Wraps the dev scanner; `down=True` simulates an unreachable clamd (every verdict is an error)."""

    def __init__(self) -> None:
        self.down, self.inner, self.calls = False, DevEicarScanner(), 0

    def scan(self, path: Path) -> ScanResult:
        self.calls += 1
        return ScanResult("error", "scanner unreachable", "test") if self.down else self.inner.scan(path)


class Actor:
    def __init__(self, app: Any, admin: psycopg.Connection, *roles: str, port: int = 41000) -> None:
        mfa = bool(set(roles) & {"editor", "eic", "admin", "office", "production", "integrity"})
        acct = make_account(admin, *roles, mfa=mfa)
        self.id: uuid.UUID = acct["id"]  # type: ignore[assignment]
        self.email: str = acct["email"]  # type: ignore[assignment]
        token, self.csrf = direct_session(admin, self.id)
        self.c = TestClient(
            app,
            client=("127.0.0.1", port),
            raise_server_exceptions=bool(__import__("os").environ.get("JETED_DEBUG_500")),
        )
        self.c.cookies.set("jeted_session", token)

    @property
    def h(self) -> dict[str, str]:
        return {"x-csrf-token": self.csrf}

    def get(self, path: str, **kw: Any) -> Any:
        return self.c.get("/api/v1" + path, headers=self.h, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.c.post("/api/v1" + path, headers=self.h, **kw)

    def put(self, path: str, **kw: Any) -> Any:
        return self.c.put("/api/v1" + path, headers=self.h, **kw)

    def patch(self, path: str, **kw: Any) -> Any:
        return self.c.patch("/api/v1" + path, headers=self.h, **kw)

    def upload(self, ms: str, data: bytes | Any, filename: str = "paper.docx", kind: str = "manuscript") -> Any:
        return self.c.post(
            f"/api/v1/manuscripts/{ms}/files",
            params={"kind": kind, "filename": filename},
            content=data,
            headers={**self.h, "content-type": "application/octet-stream"},
        )

    def new_draft(self) -> str:
        r = self.post("/manuscripts")
        assert r.status_code == 201, r.text
        return str(r.json()["id"])


def fill_draft(a: Actor, ms: str, *, docx: bytes | None = None, filename: str = "paper.docx") -> None:
    """Make a draft submittable: metadata, one corresponding author, all declarations, a clean manuscript file."""
    r = a.patch(
        f"/manuscripts/{ms}",
        json={
            "title": "Digital adoption among small enterprises in Rwanda",
            "abstract": "We study how small enterprises adopt digital payment tools and what limits adoption in practice.",
            "keywords": ["enterprise", "digital payments", "Rwanda"],
            "subject": "Enterprise development",
            "article_type": "research-article",
        },
    )
    assert r.status_code == 200, r.text
    r = a.put(
        f"/manuscripts/{ms}/authors",
        json={
            "authors": [
                {
                    "name": "Amina Uwase",
                    "affiliation": "University of Kigali",
                    "country": "RW",
                    "email": a.email,
                    "corresponding": True,
                    "credit_roles": ["writing-original-draft"],
                }
            ]
        },
    )
    assert r.status_code == 200, r.text
    r = a.put(f"/manuscripts/{ms}/declarations", json={"accepted": {k: True for k in get_policy().declarations}})
    assert r.status_code == 200, r.text
    r = a.upload(ms, docx if docx is not None else make_docx(), filename)
    assert r.status_code == 201, r.text
    assert r.json()["scan"] == "clean"


def advance(
    app: Any, admin: psycopg.Connection, ms: str, to_state: str, role: str, actor: uuid.UUID | None = None
) -> None:
    """Move a manuscript along a LEGAL edge through the real workflow engine (stands in for the B4 reviewer steps)."""
    from sqlalchemy import text

    from app.workflow import transition
    from tests.helpers import journal_id

    jid = journal_id(admin)
    with app.state.engine.connect() as c:
        c.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)})
        transition(
            c,
            get_policy(),
            manuscript_id=uuid.UUID(ms),
            to_state=to_state,
            actor_role=role,
            actor_id=actor,
            journal_id=jid,
            note="test setup",
        )
        c.commit()
        c.execute(text("RESET app.journal_id"))
        c.commit()


def state_of(admin: psycopg.Connection, ms: str) -> str:
    return str(admin.execute("SELECT state::text FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0])
