"""B0 API surface: health, readiness, public metadata, security headers, docs exposure."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def client(env: str = "test", url: str | None = None) -> TestClient:
    extra = (
        {
            "secret_key": "s" * 40,
            "mfa_key": base64.b64encode(b"k" * 32).decode(),
            "mail_transport": "smtp",
            "smtp_host": "mail.example.org",
        }
        if env == "production"
        else {}
    )
    s = Settings(env=env, database_url=url or "postgresql+psycopg://x@127.0.0.1:1/none", **extra)
    return TestClient(create_app(s))


def test_health_needs_no_database() -> None:
    r = client().get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_ready_is_503_when_database_is_down() -> None:
    assert client().get("/ready").status_code == 503


def test_ready_is_200_with_database(db_url: str) -> None:
    r = client(url=db_url.replace("postgresql://", "postgresql+psycopg://", 1)).get("/ready")
    assert r.status_code == 200 and r.json() == {"status": "ready"}


def test_security_headers_and_request_id() -> None:
    r = client().get("/health", headers={"x-request-id": "abc123"})
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-request-id"] == "abc123"


def test_request_id_is_generated_when_absent() -> None:
    assert len(client().get("/health").headers["x-request-id"]) == 32


def test_meta_is_public_and_does_not_leak_permissions() -> None:
    body = client().get("/api/v1/meta").json()
    assert "ACCEPTED" in body["states"] and body["reminder_ladder"]
    assert "permissions" not in body and "transitions" not in body
    sub = body["submission"]  # what the submission form needs; nothing about people or permissions
    assert [d["key"] for d in sub["declarations"]][:2] == ["originality", "ethics"] and all(
        d["text"] for d in sub["declarations"]
    )
    assert sub["keywords_min"] == 3 and sub["abstract_min_chars"] == 50 and "docx" in sub["allowed_ext"]
    assert "manuscript" in sub["file_kinds"] and sub["subjects"] and "methodology" in sub["credit_roles"]


@pytest.mark.parametrize("path", ["/api/docs", "/api/openapi.json"])
def test_docs_are_disabled_in_production(path: str) -> None:
    assert client("production").get(path).status_code == 404


def test_docs_available_outside_production() -> None:
    assert client("dev").get("/api/docs").status_code == 200
