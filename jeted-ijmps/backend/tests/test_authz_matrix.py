"""B1 exit criterion: the role × endpoint matrix generated from openapi.yaml (x-roles) is enforced by the running app.

For every implemented, non-public operation and every role:
  * a role listed in x-roles must NOT be refused (never 401/403);
  * a role not listed must get 403 `forbidden`;
  * no session at all must get 401.
Also: every route the app exposes under /api/v1 must be declared in openapi.yaml (undeclared endpoint = failure).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
import yaml
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.helpers import direct_session, make_account

SPEC = yaml.safe_load((Path(__file__).resolve().parent.parent / "openapi.yaml").read_text(encoding="utf-8"))
ROLES = ["author", "reviewer", "editor", "eic", "office", "production", "admin", "integrity"]
METHODS = ("get", "post", "put", "patch", "delete")


@pytest.fixture(scope="module")
def app_instance(app_url: str) -> Iterator[object]:
    app = create_app(Settings(env="test", database_url=app_url, cookie_secure=False))
    yield app
    app.state.engine.dispose()


def implemented(app: object) -> set[tuple[str, str]]:
    """Routes the running app really exposes (read from its generated schema: FastAPI wraps included routers lazily)."""
    out = {
        (m, p.removeprefix("/api/v1"))
        for p, item in app.openapi()["paths"].items()  # type: ignore[attr-defined]
        if p.startswith("/api/v1/")
        for m in item
        if m in METHODS
    }
    assert len(out) >= 10, "route discovery returned (almost) nothing — the guards below would pass vacuously"
    return out


def test_every_exposed_route_is_declared_in_openapi(app_instance: object) -> None:
    declared = {(m, p) for p, item in SPEC["paths"].items() for m in item if m in METHODS}
    assert implemented(app_instance) - declared == set(), (
        "undeclared endpoint(s): add them to openapi.yaml with x-roles/x-audit"
    )


def _cases(app: object) -> list[tuple[str, str, list[str]]]:
    return [
        (m, p, SPEC["paths"][p][m]["x-roles"])
        for (m, p) in sorted(implemented(app))
        if "public" not in SPEC["paths"][p][m]["x-roles"]
    ]


def _call(client: TestClient, method: str, path: str, csrf: str | None) -> tuple[int, str]:
    url = "/api/v1" + path.replace("{user_id}", str(uuid.uuid4()))
    headers = {"x-csrf-token": csrf} if csrf else {}
    r = client.request(
        method.upper(), url, json={} if method != "get" else None, headers=headers, follow_redirects=False
    )
    try:
        code = str(r.json().get("code", "")) if r.headers.get("content-type", "").startswith("application/") else ""
    except ValueError:
        code = ""
    return r.status_code, code


def test_matrix_is_enforced(app_instance: object, admin: psycopg.Connection) -> None:
    cases = _cases(app_instance)
    assert len(cases) >= 8
    failures: list[str] = []
    for method, path, allowed in cases:
        for role in ROLES:
            acct = make_account(admin, role, mfa=True)  # fully enrolled, so only RBAC differs
            for _ in (0,):
                token, csrf = direct_session(admin, acct["id"], mfa_passed=True)  # type: ignore[arg-type]
                c = TestClient(app_instance, client=("127.0.0.1", 40000), raise_server_exceptions=False)  # type: ignore[arg-type]
                c.cookies.set("jeted_session", token)
                status, code = _call(c, method, path, csrf)
                if role in allowed and code in {
                    "unauthenticated",
                    "forbidden",
                    "csrf",
                    "mfa_required",
                    "mfa_enrollment_required",
                }:
                    failures.append(f"{role} should be ALLOWED on {method.upper()} {path} but got {status} {code}")
                if role not in allowed and (status, code) != (403, "forbidden"):
                    failures.append(f"{role} should be DENIED on {method.upper()} {path} but got {status} {code}")
        anon = TestClient(app_instance, client=("127.0.0.1", 40001), raise_server_exceptions=False)  # type: ignore[arg-type]
        if (s := _call(anon, method, path, None)) != (401, "unauthenticated"):
            failures.append(f"anonymous on {method.upper()} {path} got {s}, expected 401 unauthenticated")
    assert not failures, "\n".join(failures)


def test_user_with_no_roles_is_denied_everywhere_role_gated(app_instance: object, admin: psycopg.Connection) -> None:
    acct = make_account(admin)  # registered but holds no role in this journal
    token, csrf = direct_session(admin, acct["id"])  # type: ignore[arg-type]
    c = TestClient(app_instance, client=("127.0.0.1", 40002), raise_server_exceptions=False)  # type: ignore[arg-type]
    c.cookies.set("jeted_session", token)
    assert _call(c, "get", "/admin/audit", csrf) == (403, "forbidden")
    assert _call(c, "put", "/admin/users/{user_id}/roles", csrf) == (403, "forbidden")
