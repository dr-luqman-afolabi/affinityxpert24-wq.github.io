"""OpenAPI contract + authorisation-matrix guards (pure, no database)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml
from openapi_spec_validator import validate

from app.policy import load_policy

ROOT = Path(__file__).resolve().parent.parent
SPEC = yaml.safe_load((ROOT / "openapi.yaml").read_text(encoding="utf-8"))
OPS = [
    (m, p, op)
    for p, item in SPEC["paths"].items()
    for m, op in item.items()
    if m in ("get", "post", "put", "patch", "delete")
]
PLANNED_ROLES: set[str] = set()


def test_openapi_is_valid() -> None:
    validate(SPEC)


def test_every_operation_declares_roles_from_the_policy() -> None:
    known = set(load_policy().permissions) | PLANNED_ROLES
    for m, p, op in OPS:
        assert op.get("x-roles"), f"{m} {p} has no x-roles"
        assert set(op["x-roles"]) <= known, f"{m} {p} uses unknown role(s)"


def test_every_mutating_operation_is_audited() -> None:
    for m, p, op in OPS:
        if m != "get" and not (
            op.get("x-read-only") or op.get("x-audit-exempt")
        ):  # x-read-only: a POST that changes nothing; x-audit-exempt: a stated reason (caller's own inbox state)
            assert op.get("x-audit"), f"{m.upper()} {p} is mutating but has no x-audit"


# Reviewed list of unauthenticated mutating endpoints. Adding one here is a security decision, not a test fix.
PUBLIC_MUTATIONS = {
    ("post", "/auth/register"),
    ("post", "/auth/verify-email"),  # single-use emailed token
    ("post", "/auth/login"),  # rate-limited, generic errors
    ("post", "/auth/password-reset/request"),  # always 202, rate-limited, never reveals whether the address exists
    ("post", "/auth/password-reset/confirm"),  # single-use hashed token, 1 hour, revokes all sessions
    (
        "post",
        "/reviews/invitations/respond",
    ),  # single-use hashed token in the BODY (not the URL), expires; accepting needs the invited account's sign-in
    (
        "post",
        "/reviews/invitations/preview",
    ),  # read-only; token in the body; shows title/abstract/keywords only; failures are throttled per IP
}


def test_public_mutations_are_exactly_the_reviewed_list() -> None:
    found = {(m, p) for m, p, op in OPS if "public" in op["x-roles"] and m != "get"}
    assert found == PUBLIC_MUTATIONS


def test_admin_cannot_reach_decision_or_identity_endpoints() -> None:
    for m, p, op in OPS:
        if "decision" in p or "identity" in p:
            assert "admin" not in op["x-roles"], f"{m} {p} must not be admin-accessible"


def test_authz_matrix_is_up_to_date() -> None:
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "authz_matrix.py"), "--check"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr + done.stdout


def test_policy_json_matches_schema_enum() -> None:
    sql = (ROOT / "schema.sql").read_text(encoding="utf-8")
    line = next(ln for ln in sql.splitlines() if ln.startswith("CREATE TYPE ms_state"))
    enum = {part.strip("'") for part in line.split("(")[1].split(")")[0].split(",")}
    assert enum == set(json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))["states"])
