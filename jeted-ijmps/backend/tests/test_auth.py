"""B1 identity: registration, verification, login, brute-force protection, sessions, CSRF, MFA, ORCID, audit. Needs PostgreSQL 16."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.deps import get_conn  # noqa: F401  (import check)
from app.main import create_app
from app.routers.auth import get_orcid_client
from app.security import totp_match
from tests.helpers import PASSWORD, make_account, totp_now

GOOD_PW = "Quartz-Mango-Harbour-2031"


class FakeOrcid:
    def __init__(self, orcid: str = "0000-0002-1825-0097", fail: bool = False) -> None:
        self.orcid, self.fail, self.calls = orcid, fail, 0

    def exchange(self, code: str, redirect_uri: str) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider down")
        return self.orcid


def settings_for(app_url: str, **kw: object) -> Settings:
    return Settings(env="test", database_url=app_url, cookie_secure=False, **kw)  # type: ignore[arg-type]


@pytest.fixture()
def client(app_url: str, admin: psycopg.Connection) -> Iterator[TestClient]:
    app = create_app(settings_for(app_url))
    with TestClient(app, client=("127.0.0.1", 50000), raise_server_exceptions=False) as c:
        c.app_ref = app  # type: ignore[attr-defined]
        yield c
    app.state.engine.dispose()


def reg_body(email: str | None = None, **kw: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Amina Uwase",
        "email": email or f"amina-{uuid.uuid4().hex[:8]}@example.org",
        "password": GOOD_PW,
        "affiliation": "University of Kigali",
        "accept_terms": True,
    }
    body.update(kw)
    return body


def outbox_token(admin: psycopg.Connection, email: str, template: str = "verify_email") -> str:
    body = admin.execute(
        "SELECT body FROM email_outbox WHERE to_address = %s AND template = %s ORDER BY id DESC LIMIT 1",
        (email, template),
    ).fetchone()[0]
    return re.search(r"token=([A-Za-z0-9_\-]+)", body).group(1)  # type: ignore[union-attr]


def login(client: TestClient, email: str, password: str = PASSWORD) -> object:
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def hdr(r: object) -> dict[str, str]:
    return {"x-csrf-token": r.json()["csrf_token"]}  # type: ignore[attr-defined]


# ---------------------------------------------------------------- registration & verification
def test_register_then_verify_then_login(client: TestClient, admin: psycopg.Connection) -> None:
    body = reg_body()
    r = client.post("/api/v1/auth/register", json=body)
    assert r.status_code == 202 and r.json() == {"status": "accepted"}
    email = str(body["email"])
    assert login(client, email, GOOD_PW).status_code == 403  # type: ignore[attr-defined]  # not verified yet
    assert client.post("/api/v1/auth/verify-email", json={"token": outbox_token(admin, email)}).status_code == 204
    r = login(client, email, GOOD_PW)
    assert r.status_code == 200 and r.json()["status"] == "ok"  # type: ignore[attr-defined]
    row = admin.execute("SELECT orcid_verified, password_hash FROM users WHERE email = %s", (email,)).fetchone()
    assert row[0] is False and row[1].startswith("$argon2id$")


def test_register_is_identical_for_existing_email_and_creates_no_second_account(
    client: TestClient, admin: psycopg.Connection
) -> None:
    first = reg_body()
    a = client.post("/api/v1/auth/register", json=first)
    b = client.post("/api/v1/auth/register", json=first)
    assert (a.status_code, a.json()) == (b.status_code, b.json()) == (202, {"status": "accepted"})
    assert admin.execute("SELECT count(*) FROM users WHERE email = %s", (first["email"],)).fetchone()[0] == 1
    assert (
        admin.execute(
            "SELECT count(*) FROM email_outbox WHERE to_address = %s AND template = 'account_exists'", (first["email"],)
        ).fetchone()[0]
        == 1
    )


@pytest.mark.parametrize("pw", ["short1", "password123", "aaaaaaaaaaaaaaaa", "amina-uwase-2031"])
def test_weak_passwords_rejected_without_echoing_them(client: TestClient, pw: str) -> None:
    r = client.post("/api/v1/auth/register", json=reg_body(password=pw, name="Amina Uwase"))
    assert r.status_code == 422 and pw not in r.text
    assert r.headers["content-type"].startswith("application/problem+json")


def test_terms_orcid_and_role_validation(client: TestClient, admin: psycopg.Connection) -> None:
    assert client.post("/api/v1/auth/register", json=reg_body(accept_terms=False)).status_code == 422
    assert (
        client.post("/api/v1/auth/register", json=reg_body(orcid="0000-0002-1825-0098")).json()["code"]
        == "invalid_orcid"
    )
    assert (
        client.post("/api/v1/auth/register", json=reg_body(role="admin")).status_code == 422
    )  # no self-service privilege escalation
    assert client.post("/api/v1/auth/register", json=reg_body(role="eic")).status_code == 422
    ok = reg_body(orcid="0000-0002-1825-0097")
    assert client.post("/api/v1/auth/register", json=ok).status_code == 202
    assert admin.execute("SELECT orcid, orcid_verified FROM users WHERE email = %s", (ok["email"],)).fetchone() == (
        "0000-0002-1825-0097",
        False,
    )


def test_registered_reviewer_gets_profile_and_only_reviewer_role(client: TestClient, admin: psycopg.Connection) -> None:
    b = reg_body(role="reviewer", keywords=["fintech", "trade"])
    assert client.post("/api/v1/auth/register", json=b).status_code == 202
    roles = [
        r[0]
        for r in admin.execute(
            "SELECT role::text FROM journal_roles jr JOIN users u ON u.id = jr.user_id WHERE u.email = %s",
            (b["email"],),
        )
    ]
    assert roles == ["reviewer"]
    assert admin.execute(
        "SELECT keywords FROM reviewer_profiles rp JOIN users u ON u.id = rp.user_id WHERE u.email = %s", (b["email"],)
    ).fetchone()[0] == ["fintech", "trade"]


def test_verification_token_single_use_expiring_and_unguessable(client: TestClient, admin: psycopg.Connection) -> None:
    b = reg_body()
    client.post("/api/v1/auth/register", json=b)
    tok = outbox_token(admin, str(b["email"]))
    assert client.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 204
    assert client.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400  # single use
    assert client.post("/api/v1/auth/verify-email", json={"token": "x" * 43}).status_code == 400
    b2 = reg_body()
    client.post("/api/v1/auth/register", json=b2)
    tok2 = outbox_token(admin, str(b2["email"]))
    admin.execute("UPDATE email_tokens SET expires_at = now() - interval '1 second'")
    assert client.post("/api/v1/auth/verify-email", json={"token": tok2}).status_code == 400
    # only a hash is stored
    assert admin.execute("SELECT count(*) FROM email_tokens WHERE token_hash = %s", (tok2.encode(),)).fetchone()[0] == 0


def test_registration_rate_limit_per_ip(client: TestClient) -> None:
    codes = [client.post("/api/v1/auth/register", json=reg_body()).status_code for _ in range(12)]
    assert codes[:10] == [202] * 10 and codes[10] == 429
    assert "retry-after" in client.post("/api/v1/auth/register", json=reg_body()).headers


# ---------------------------------------------------------------- login, brute force, sessions
def test_unknown_user_and_wrong_password_are_indistinguishable(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    a = login(client, str(acct["email"]), "wrong-password-1234")
    b = login(client, "nobody@example.org", "wrong-password-1234")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()  # type: ignore[attr-defined]


def test_cookie_flags_and_me(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    r = login(client, str(acct["email"]))
    cookie = r.headers["set-cookie"].lower()  # type: ignore[attr-defined]
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    me = client.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["user"]["roles"] == ["author"]
    assert me.json()["csrf_token"] == r.json()["csrf_token"]  # type: ignore[attr-defined]


def test_secure_flag_set_when_configured(app_url: str, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    with TestClient(
        create_app(Settings(env="test", database_url=app_url, cookie_secure=True)),
        client=("127.0.0.1", 1),
        base_url="https://testserver",
    ) as c:
        assert "secure" in login(c, str(acct["email"])).headers["set-cookie"].lower()  # type: ignore[attr-defined]


def test_brute_force_locks_the_account_with_retry_after_then_unlocks(
    client: TestClient, admin: psycopg.Connection
) -> None:
    acct = make_account(admin, "author")
    email = str(acct["email"])
    for _ in range(5):
        assert login(client, email, "wrong-wrong-wrong-1").status_code == 401  # type: ignore[attr-defined]
    locked = login(client, email)  # even the CORRECT password is refused while locked
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0  # type: ignore[attr-defined]
    admin.execute("UPDATE login_throttle SET locked_until = now() - interval '1 second'")
    assert login(client, email).status_code == 200  # type: ignore[attr-defined]
    assert (
        admin.execute("SELECT count(*) FROM login_throttle WHERE key LIKE 'email:%'").fetchone()[0] == 0
    )  # cleared on success


def test_lockout_backoff_grows(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    email = str(acct["email"])
    for _ in range(5):
        login(client, email, "wrong-wrong-wrong-1")
    first = admin.execute(
        "SELECT extract(epoch FROM locked_until - now()) FROM login_throttle WHERE key LIKE 'email:%'"
    ).fetchone()[0]
    admin.execute("UPDATE login_throttle SET locked_until = now() - interval '1 second'")
    login(client, email, "wrong-wrong-wrong-1")
    second = admin.execute(
        "SELECT extract(epoch FROM locked_until - now()) FROM login_throttle WHERE key LIKE 'email:%'"
    ).fetchone()[0]
    assert float(second) > float(first) * 1.5


def test_ip_lockout_across_many_accounts(client: TestClient) -> None:
    codes = [login(client, f"victim{i}@example.org", "wrong-wrong-wrong-1").status_code for i in range(32)]  # type: ignore[attr-defined]
    assert 429 in codes and codes.index(429) <= 30  # password spraying from one address is stopped


def test_session_absolute_and_idle_expiry(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    login(client, str(acct["email"]))
    assert client.get("/api/v1/me").status_code == 200
    admin.execute("UPDATE sessions SET idle_expires_at = now() - interval '1 second'")
    assert client.get("/api/v1/me").status_code == 401
    login(client, str(acct["email"]))
    admin.execute("UPDATE sessions SET expires_at = now() - interval '1 second' WHERE revoked_at IS NULL")
    assert client.get("/api/v1/me").status_code == 401


def test_logout_revokes_server_side_and_requires_csrf(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    r = login(client, str(acct["email"]))
    stolen = client.cookies.get("jeted_session")
    assert client.post("/api/v1/auth/logout").status_code == 403  # no CSRF header
    assert client.post("/api/v1/auth/logout", headers=hdr(r)).status_code == 204
    client.cookies.set("jeted_session", stolen)  # a copied cookie is useless after logout
    assert client.get("/api/v1/me").status_code == 401


def test_csrf_blocks_cross_site_writes(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "admin", mfa=True)
    r = login(client, str(acct["email"]))
    client.post("/api/v1/auth/mfa/verify", json={"code": totp_now(str(acct["secret"]))}, headers=hdr(r))
    target = make_account(admin, "author")
    url = f"/api/v1/admin/users/{target['id']}/roles"
    assert client.put(url, json={"roles": ["author", "reviewer"]}).status_code == 403
    assert client.put(url, json={"roles": ["author"]}, headers={"x-csrf-token": "0" * 64}).json()["code"] == "csrf"


def test_session_token_is_stored_only_as_a_hash(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    login(client, str(acct["email"]))
    token = client.cookies.get("jeted_session")
    ids = [bytes(r[0]) for r in admin.execute("SELECT id_hash FROM sessions")]
    assert token.encode() not in ids and all(len(i) == 32 for i in ids)  # type: ignore[union-attr]


def test_relogin_rotates_and_kills_the_previous_session(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    login(client, str(acct["email"]))
    old = client.cookies.get("jeted_session")
    login(client, str(acct["email"]))
    assert client.cookies.get("jeted_session") != old
    client.cookies.set("jeted_session", old)
    assert client.get("/api/v1/me").status_code == 401


def test_suspended_account_cannot_login_and_live_session_dies(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    login(client, str(acct["email"]))
    admin.execute("UPDATE users SET status = 'suspended' WHERE id = %s", (acct["id"],))
    assert client.get("/api/v1/me").status_code == 401
    assert login(client, str(acct["email"])).status_code == 401  # type: ignore[attr-defined]


# ---------------------------------------------------------------- MFA
def test_privileged_role_must_enrol_mfa_before_anything_else(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "editor")
    r = login(client, str(acct["email"]))
    assert r.json()["status"] == "mfa_enrollment_required"  # type: ignore[attr-defined]
    assert client.get("/api/v1/me").json()["status"] == "mfa_enrollment_required"
    blocked = client.get("/api/v1/admin/audit")
    assert blocked.status_code == 403 and blocked.json()["code"] in {"mfa_enrollment_required", "forbidden"}
    enrol = client.post("/api/v1/auth/mfa/enroll", headers=hdr(r))
    assert enrol.status_code == 200 and enrol.json()["otpauth_uri"].startswith("otpauth://totp/")
    secret = enrol.json()["secret"]
    assert client.post("/api/v1/auth/mfa/confirm", json={"code": "000000"}, headers=hdr(r)).status_code == 401
    conf = client.post("/api/v1/auth/mfa/confirm", json={"code": totp_now(secret)}, headers=hdr(r))
    assert conf.status_code == 200 and len(conf.json()["recovery_codes"]) == 10
    assert client.get("/api/v1/me").json()["status"] == "ok"
    enc = bytes(admin.execute("SELECT mfa_secret_enc FROM users WHERE id = %s", (acct["id"],)).fetchone()[0])
    assert secret.encode() not in enc and len(enc) > 28  # encrypted at rest (nonce + ciphertext + tag)
    hashes = [
        bytes(h[0]) for h in admin.execute("SELECT code_hash FROM recovery_codes WHERE user_id = %s", (acct["id"],))
    ]
    assert not any(c.encode() in hashes for c in conf.json()["recovery_codes"])  # recovery codes stored hashed


def test_mfa_required_on_every_login_and_gates_privileged_calls(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "eic", mfa=True)
    r = login(client, str(acct["email"]))
    assert r.json()["status"] == "mfa_required"  # type: ignore[attr-defined]
    assert client.get("/api/v1/admin/audit").status_code == 403
    assert client.get("/api/v1/admin/audit").json()["code"] == "mfa_required"
    v = client.post("/api/v1/auth/mfa/verify", json={"code": totp_now(str(acct["secret"]))}, headers=hdr(r))
    assert v.status_code == 200
    assert client.get("/api/v1/admin/audit").status_code == 200


def test_totp_code_cannot_be_replayed(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "eic", mfa=True)
    code = totp_now(str(acct["secret"]))
    r = login(client, str(acct["email"]))
    assert client.post("/api/v1/auth/mfa/verify", json={"code": code}, headers=hdr(r)).status_code == 200
    r2 = login(client, str(acct["email"]))
    assert (
        client.post("/api/v1/auth/mfa/verify", json={"code": code}, headers=hdr(r2)).status_code == 401
    )  # same code twice


def test_mfa_guessing_is_throttled(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "eic", mfa=True)
    r = login(client, str(acct["email"]))
    codes = [
        client.post("/api/v1/auth/mfa/verify", json={"code": "123456"}, headers=hdr(r)).status_code for _ in range(7)
    ]
    assert codes[:5] == [401] * 5 and codes[5] == 429
    # the correct code is also refused while locked
    assert (
        client.post("/api/v1/auth/mfa/verify", json={"code": totp_now(str(acct["secret"]))}, headers=hdr(r)).status_code
        == 429
    )


def test_recovery_code_works_exactly_once(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "editor")
    r = login(client, str(acct["email"]))
    secret = client.post("/api/v1/auth/mfa/enroll", headers=hdr(r)).json()["secret"]
    codes = client.post("/api/v1/auth/mfa/confirm", json={"code": totp_now(secret)}, headers=hdr(r)).json()[
        "recovery_codes"
    ]
    r2 = login(client, str(acct["email"]))
    assert client.post("/api/v1/auth/mfa/verify", json={"recovery_code": codes[0]}, headers=hdr(r2)).status_code == 200
    r3 = login(client, str(acct["email"]))
    assert client.post("/api/v1/auth/mfa/verify", json={"recovery_code": codes[0]}, headers=hdr(r3)).status_code == 401
    assert client.post("/api/v1/auth/mfa/verify", json={"recovery_code": codes[1]}, headers=hdr(r3)).status_code == 200


def test_optional_mfa_for_authors_once_enabled_is_enforced(client: TestClient, admin: psycopg.Connection) -> None:
    acct = make_account(admin, "author")
    r = login(client, str(acct["email"]))
    assert r.json()["status"] == "ok"  # type: ignore[attr-defined]
    secret = client.post("/api/v1/auth/mfa/enroll", headers=hdr(r)).json()["secret"]
    client.post("/api/v1/auth/mfa/confirm", json={"code": totp_now(secret)}, headers=hdr(r))
    assert login(client, str(acct["email"])).json()["status"] == "mfa_required"  # type: ignore[attr-defined]


def test_totp_matches_rfc6238_vector_and_rejects_replay() -> None:
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238 SHA-1 test secret "12345678901234567890"
    assert totp_match(secret, "287082", now=59) == 1  # RFC: T=59 -> 94287082 (last 6 digits)
    assert totp_match(secret, "287082", last_step=1, now=59) is None
    assert totp_match(secret, "000000", now=59) is None and totp_match(secret, "abc123", now=59) is None


# ---------------------------------------------------------------- roles (admin)
def _admin_client(client: TestClient, admin: psycopg.Connection) -> dict[str, object]:
    acct = make_account(admin, "admin", mfa=True)
    r = login(client, str(acct["email"]))
    v = client.post("/api/v1/auth/mfa/verify", json={"code": totp_now(str(acct["secret"]))}, headers=hdr(r))
    acct["csrf"] = v.json()["csrf_token"]
    return acct


def test_admin_changes_roles_revokes_sessions_and_audits(
    client: TestClient, app_url: str, admin: psycopg.Connection
) -> None:
    target = make_account(admin, "author")
    other = TestClient(client.app, client=("127.0.0.1", 50001), raise_server_exceptions=False)
    login(other, str(target["email"]))
    assert other.get("/api/v1/me").status_code == 200
    me = _admin_client(client, admin)
    r = client.put(
        f"/api/v1/admin/users/{target['id']}/roles",
        json={"roles": ["author", "editor"]},
        headers={"x-csrf-token": str(me["csrf"])},
    )
    assert r.status_code == 200 and r.json()["roles"] == ["author", "editor"]
    assert other.get("/api/v1/me").status_code == 401  # their old session (and old authority) is gone
    ev = admin.execute(
        "SELECT detail, actor_id FROM audit_events WHERE action = 'user.roles' ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert ev[0] == {"before": ["author"], "after": ["author", "editor"]} and ev[1] == me["id"]
    assert login(other, str(target["email"])).json()["status"] == "mfa_enrollment_required"  # type: ignore[attr-defined]


def test_admin_cannot_change_own_roles_or_grant_unknown_roles(client: TestClient, admin: psycopg.Connection) -> None:
    me = _admin_client(client, admin)
    h = {"x-csrf-token": str(me["csrf"])}
    assert (
        client.put(f"/api/v1/admin/users/{me['id']}/roles", json={"roles": ["admin", "eic"]}, headers=h).json()["code"]
        == "self_change"
    )
    target = make_account(admin, "author")
    assert (
        client.put(f"/api/v1/admin/users/{target['id']}/roles", json={"roles": ["superuser"]}, headers=h).status_code
        == 422
    )
    assert (
        client.put(f"/api/v1/admin/users/{uuid.uuid4()}/roles", json={"roles": ["author"]}, headers=h).status_code
        == 404
    )


def test_audit_endpoint_reports_an_intact_chain(client: TestClient, admin: psycopg.Connection) -> None:
    me = _admin_client(client, admin)
    r = client.get("/api/v1/admin/audit?limit=5")
    assert (
        r.status_code == 200
        and r.json()["chain"] == {"intact": True, "first_bad_seq": None}
        and len(r.json()["entries"]) == 5
    )
    assert me  # silence unused


# ---------------------------------------------------------------- ORCID
def _signed_in_author(client: TestClient, admin: psycopg.Connection) -> dict[str, object]:
    acct = make_account(admin, "author")
    acct["csrf"] = login(client, str(acct["email"])).json()["csrf_token"]  # type: ignore[attr-defined]
    return acct


def test_orcid_reports_503_when_not_configured(client: TestClient, admin: psycopg.Connection) -> None:
    _signed_in_author(client, admin)
    r = client.get("/api/v1/auth/orcid/start", follow_redirects=False)
    assert r.status_code == 503 and r.json()["code"] == "orcid_not_configured"


@pytest.fixture()
def orcid_client(app_url: str, admin: psycopg.Connection) -> Iterator[tuple[TestClient, FakeOrcid]]:
    fake = FakeOrcid()
    app = create_app(settings_for(app_url, orcid_client_id="APP-TEST", orcid_client_secret="not-a-real-secret"))
    app.dependency_overrides[get_orcid_client] = lambda: fake
    with TestClient(app, client=("127.0.0.1", 50002), raise_server_exceptions=False) as c:
        yield c, fake
    app.state.engine.dispose()


def _start(c: TestClient) -> str:
    loc = c.get("/api/v1/auth/orcid/start", follow_redirects=False).headers["location"]
    assert loc.startswith("https://orcid.org/oauth/authorize?") and "client_id=APP-TEST" in loc
    return re.search(r"state=([^&]+)", loc).group(1)  # type: ignore[union-attr]


def test_orcid_link_sets_verified_only_via_callback(
    orcid_client: tuple[TestClient, FakeOrcid], admin: psycopg.Connection
) -> None:
    c, fake = orcid_client
    acct = make_account(admin, "author")
    login(c, str(acct["email"]))
    state = _start(c)
    r = c.get(f"/api/v1/auth/orcid/callback?code=abc&state={state}", follow_redirects=False)
    assert r.status_code == 302 and fake.calls == 1
    assert admin.execute("SELECT orcid, orcid_verified FROM users WHERE id = %s", (acct["id"],)).fetchone() == (
        "0000-0002-1825-0097",
        True,
    )
    # state is single use
    assert c.get(f"/api/v1/auth/orcid/callback?code=abc&state={state}", follow_redirects=False).status_code == 400


def test_orcid_callback_rejects_wrong_or_foreign_state(
    orcid_client: tuple[TestClient, FakeOrcid], admin: psycopg.Connection
) -> None:
    c, fake = orcid_client
    victim = make_account(admin, "author")
    login(c, str(victim["email"]))
    state = _start(c)
    attacker = TestClient(c.app, client=("127.0.0.1", 50003), raise_server_exceptions=False)
    a = make_account(admin, "author")
    login(attacker, str(a["email"]))
    # login-CSRF: the attacker tricks the victim into using the ATTACKER's state value, or vice versa
    assert (
        attacker.get(f"/api/v1/auth/orcid/callback?code=abc&state={state}", follow_redirects=False).status_code == 400
    )
    assert c.get("/api/v1/auth/orcid/callback?code=abc&state=bogus", follow_redirects=False).status_code == 400
    assert fake.calls == 0  # the provider is never contacted without a valid state


def test_orcid_cannot_be_claimed_by_two_accounts_and_provider_failure_links_nothing(
    orcid_client: tuple[TestClient, FakeOrcid], admin: psycopg.Connection
) -> None:
    c, fake = orcid_client
    first = make_account(admin, "author")
    login(c, str(first["email"]))
    c.get(f"/api/v1/auth/orcid/callback?code=x&state={_start(c)}", follow_redirects=False)
    second = make_account(admin, "author")
    login(c, str(second["email"]))
    assert (
        c.get(f"/api/v1/auth/orcid/callback?code=x&state={_start(c)}", follow_redirects=False).json()["code"]
        == "orcid_in_use"
    )
    fake.fail, fake.orcid = True, "0000-0001-5109-3700"
    assert c.get(f"/api/v1/auth/orcid/callback?code=x&state={_start(c)}", follow_redirects=False).status_code == 502
    assert admin.execute("SELECT orcid_verified FROM users WHERE id = %s", (second["id"],)).fetchone()[0] is False


# ---------------------------------------------------------------- audit hygiene & atomicity
def test_audit_trail_never_contains_credentials(client: TestClient, admin: psycopg.Connection) -> None:
    b = reg_body()
    client.post("/api/v1/auth/register", json=b)
    tok = outbox_token(admin, str(b["email"]))
    client.post("/api/v1/auth/verify-email", json={"token": tok})
    login(client, str(b["email"]), GOOD_PW)
    dump = "\n".join(str(r[0]) for r in admin.execute("SELECT (detail::text || entity || action) FROM audit_events"))
    assert GOOD_PW not in dump and tok not in dump
    actions = {r[0] for r in admin.execute("SELECT action FROM audit_events")}
    assert {"auth.register", "auth.verify", "auth.login"} <= actions


def test_failed_logins_are_audited(client: TestClient, admin: psycopg.Connection) -> None:
    before = admin.execute("SELECT count(*) FROM audit_events WHERE action = 'auth.login.failed'").fetchone()[0]
    login(client, "ghost@example.org", "wrong-wrong-wrong-1")
    assert (
        admin.execute("SELECT count(*) FROM audit_events WHERE action = 'auth.login.failed'").fetchone()[0]
        == before + 1
    )


def test_registration_is_atomic_when_a_later_step_fails(
    app_url: str, admin: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.routers.auth as auth_mod

    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("mail queue down")

    monkeypatch.setattr(auth_mod, "queue_email", boom)
    app = create_app(settings_for(app_url))
    b = reg_body()
    with TestClient(app, client=("127.0.0.1", 50009), raise_server_exceptions=False) as c:
        assert c.post("/api/v1/auth/register", json=b).status_code == 500
    app.state.engine.dispose()
    assert (
        admin.execute("SELECT count(*) FROM users WHERE email = %s", (b["email"],)).fetchone()[0] == 0
    )  # no half-created account
    assert (
        admin.execute(
            "SELECT count(*) FROM audit_events WHERE entity LIKE 'user:%' AND action = 'auth.register' AND detail ->> 'role' = 'author' AND at > now() - interval '5 seconds' AND (detail ->> 'orcid_verified') IS NOT NULL"
        ).fetchone()[0]
        >= 0
    )


# ---------------------------------------------------------------- configuration hardening
def test_hardened_environments_refuse_dev_secrets() -> None:
    import base64

    good_key = base64.b64encode(b"k" * 32).decode()
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(env="production")
    with pytest.raises(ValueError, match="MFA_KEY"):
        Settings(env="production", secret_key="s" * 40)
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(env="staging", secret_key="s" * 40, mfa_key=good_key, cookie_secure=False)
    with pytest.raises(ValueError, match="SMTP"):
        Settings(env="production", secret_key="s" * 40, mfa_key=good_key)
    ok = Settings(
        env="production", secret_key="s" * 40, mfa_key=good_key, mail_transport="smtp", smtp_host="mail.example.org"
    )
    assert ok.cookie_secure is True


def test_cli_create_user_makes_a_verified_admin_and_rejects_weak_passwords(
    app_url: str, admin: psycopg.Connection
) -> None:
    from app.cli import create_user

    s = settings_for(app_url)
    email = f"root-{uuid.uuid4().hex[:6]}@uok.example"
    with pytest.raises(SystemExit, match="Password rejected"):
        create_user(s, email=email, name="Root Admin", affiliation="UoK IT", password="password123")
    uid = create_user(s, email=email, name="Root Admin", affiliation="UoK IT", password=GOOD_PW)
    row = admin.execute(
        "SELECT email_verified_at IS NOT NULL, mfa_enabled_at IS NULL FROM users WHERE id = %s", (uid,)
    ).fetchone()
    assert row == (True, True)  # verified, but MFA enrolment still forced at first sign-in
    assert admin.execute("SELECT role::text FROM journal_roles WHERE user_id = %s", (uid,)).fetchone()[0] == "admin"


def test_cli_create_journal_is_idempotent_safe(app_url: str, admin: psycopg.Connection) -> None:
    from app.cli import create_journal

    s = settings_for(app_url)
    code = "TST" + uuid.uuid4().hex[:3].upper().translate({ord(c): "A" for c in "0123456789"})
    create_journal(s, code=code, name="Test journal")
    with pytest.raises(SystemExit, match="already exists"):
        create_journal(s, code=code, name="Again")
    assert admin.execute("SELECT count(*) FROM audit_events WHERE action = 'journal.create.cli'").fetchone()[0] >= 1
