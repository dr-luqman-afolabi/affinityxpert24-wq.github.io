"""Password reset (emailed single-use token) and authenticated password change. Needs PostgreSQL 16."""

from __future__ import annotations

import psycopg
from fastapi.testclient import TestClient

from tests.helpers import PASSWORD, make_account, totp_now
from tests.test_auth import GOOD_PW, client, hdr, login, outbox_token, reg_body  # noqa: F401  (client is a fixture)

NEW_PW = "Violet-Lantern-Granite-4417"
REQ = "/api/v1/auth/password-reset/request"
CONF = "/api/v1/auth/password-reset/confirm"


def token_for(admin: psycopg.Connection, email: str) -> str:
    return outbox_token(admin, email, "password_reset")


def count(admin: psycopg.Connection, sql: str, *args: object) -> int:
    return int(admin.execute(sql, args).fetchone()[0])  # type: ignore[index]


# ---------------------------------------------------------------- request
def test_request_is_identical_for_known_and_unknown_addresses(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    a = client.post(REQ, json={"email": acct["email"]})
    b = client.post(REQ, json={"email": "nobody-at-all@example.org"})
    assert (a.status_code, a.json()) == (b.status_code, b.json()) == (202, {"status": "accepted"})
    assert (
        count(
            admin,
            "SELECT count(*) FROM email_outbox WHERE to_address = %s AND template = 'password_reset'",
            acct["email"],
        )
        == 1
    )
    assert (
        count(admin, "SELECT count(*) FROM email_outbox WHERE to_address = 'nobody-at-all@example.org'") == 0
    )  # nothing is sent to strangers


def test_token_is_stored_only_as_a_hash_with_a_one_hour_expiry(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    client.post(REQ, json={"email": acct["email"]})
    tok = token_for(admin, str(acct["email"]))
    assert count(admin, "SELECT count(*) FROM email_tokens WHERE token_hash = %s", tok.encode()) == 0
    hours = admin.execute(
        "SELECT extract(epoch FROM expires_at - now()) / 3600 FROM email_tokens WHERE user_id = %s AND purpose = 'reset_password'",
        (acct["id"],),
    ).fetchone()[0]
    assert 0.9 < float(hours) <= 1.0


def test_suspended_accounts_get_no_token(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    admin.execute("UPDATE users SET status = 'suspended' WHERE id = %s", (acct["id"],))
    assert client.post(REQ, json={"email": acct["email"]}).status_code == 202
    assert count(admin, "SELECT count(*) FROM email_tokens WHERE user_id = %s", acct["id"]) == 0


def test_a_newer_request_invalidates_the_older_link(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    client.post(REQ, json={"email": acct["email"]})
    old = token_for(admin, str(acct["email"]))
    client.post(REQ, json={"email": acct["email"]})
    new = token_for(admin, str(acct["email"]))
    assert old != new
    assert client.post(CONF, json={"token": old, "new_password": NEW_PW}).status_code == 400
    assert client.post(CONF, json={"token": new, "new_password": NEW_PW}).status_code == 204


def test_mail_bombing_one_address_is_capped_silently(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    codes = [client.post(REQ, json={"email": acct["email"]}).status_code for _ in range(8)]
    assert codes == [202] * 8  # the caller cannot tell the cap was hit (no oracle)
    assert (
        count(
            admin,
            "SELECT count(*) FROM email_outbox WHERE to_address = %s AND template = 'password_reset'",
            acct["email"],
        )
        == 5
    )


def test_request_flood_from_one_ip_is_rate_limited(client: TestClient) -> None:  # noqa: F811
    codes = [client.post(REQ, json={"email": f"flood{i}@example.org"}).status_code for i in range(23)]
    assert codes[:20] == [202] * 20 and 429 in codes[20:]


# ---------------------------------------------------------------- confirm
def test_reset_changes_the_password_and_the_token_is_single_use(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    client.post(REQ, json={"email": acct["email"]})
    tok = token_for(admin, str(acct["email"]))
    assert client.post(CONF, json={"token": tok, "new_password": NEW_PW}).status_code == 204
    assert login(client, str(acct["email"]), PASSWORD).status_code == 401  # type: ignore[attr-defined]  # old password is dead
    assert login(client, str(acct["email"]), NEW_PW).status_code == 200  # type: ignore[attr-defined]
    assert client.post(CONF, json={"token": tok, "new_password": GOOD_PW}).status_code == 400  # cannot be replayed
    assert (
        admin.execute("SELECT password_hash LIKE '$argon2id$%%' FROM users WHERE id = %s", (acct["id"],)).fetchone()[0]
        is True
    )


def test_expired_garbage_and_wrong_purpose_tokens_are_rejected(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    client.post(REQ, json={"email": acct["email"]})
    tok = token_for(admin, str(acct["email"]))
    assert client.post(CONF, json={"token": "x" * 43, "new_password": NEW_PW}).status_code == 400
    admin.execute("UPDATE email_tokens SET expires_at = now() - interval '1 second' WHERE user_id = %s", (acct["id"],))
    assert client.post(CONF, json={"token": tok, "new_password": NEW_PW}).status_code == 400
    # an email-verification token must not work as a reset token
    b = reg_body()
    client.post("/api/v1/auth/register", json=b)
    verify_tok = outbox_token(admin, str(b["email"]))
    assert client.post(CONF, json={"token": verify_tok, "new_password": NEW_PW}).status_code == 400
    # ...and a reset token must not verify an email address
    client.post(REQ, json={"email": b["email"]})
    assert (
        client.post("/api/v1/auth/verify-email", json={"token": token_for(admin, str(b["email"]))}).status_code == 400
    )


def test_weak_new_password_is_refused_without_burning_the_token(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    client.post(REQ, json={"email": acct["email"]})
    tok = token_for(admin, str(acct["email"]))
    r = client.post(CONF, json={"token": tok, "new_password": "password123"})
    assert r.status_code == 422 and r.json()["code"] == "weak_password" and "password123" not in r.text
    assert (
        client.post(CONF, json={"token": tok, "new_password": NEW_PW}).status_code == 204
    )  # the user can simply try again


def test_reset_signs_out_every_session(client: TestClient, app_url: str, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    login(client, str(acct["email"]))
    assert client.get("/api/v1/me").status_code == 200
    anon = TestClient(client.app, client=("127.0.0.1", 50020), raise_server_exceptions=False)
    anon.post(REQ, json={"email": acct["email"]})
    assert (
        anon.post(CONF, json={"token": token_for(admin, str(acct["email"])), "new_password": NEW_PW}).status_code == 204
    )
    assert client.get("/api/v1/me").status_code == 401  # a thief who held the old session is out
    assert count(admin, "SELECT count(*) FROM sessions WHERE user_id = %s AND revoked_at IS NULL", acct["id"]) == 0


def test_reset_does_not_remove_mfa(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "eic", mfa=True)
    client.post(REQ, json={"email": acct["email"]})
    assert (
        client.post(CONF, json={"token": token_for(admin, str(acct["email"])), "new_password": NEW_PW}).status_code
        == 204
    )
    r = login(client, str(acct["email"]), NEW_PW)
    assert r.json()["status"] == "mfa_required"  # type: ignore[attr-defined]  # mailbox access alone never defeats the second factor
    assert client.get("/api/v1/admin/audit").status_code == 403
    v = client.post("/api/v1/auth/mfa/verify", json={"code": totp_now(str(acct["secret"]))}, headers=hdr(r))
    assert v.status_code == 200


def test_reset_clears_a_brute_force_lockout(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    for _ in range(5):
        login(client, str(acct["email"]), "wrong-wrong-wrong-1")
    assert login(client, str(acct["email"]), PASSWORD).status_code == 429  # type: ignore[attr-defined]
    client.post(REQ, json={"email": acct["email"]})
    client.post(CONF, json={"token": token_for(admin, str(acct["email"])), "new_password": NEW_PW})
    admin.execute(
        "DELETE FROM login_throttle WHERE key LIKE 'ip:%'"
    )  # isolate: only the per-account lock is under test
    assert login(client, str(acct["email"]), NEW_PW).status_code == 200  # type: ignore[attr-defined]


def test_reset_verifies_a_never_verified_address(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    b = reg_body()
    client.post("/api/v1/auth/register", json=b)  # never clicks the verification link
    client.post(REQ, json={"email": b["email"]})
    assert (
        client.post(CONF, json={"token": token_for(admin, str(b["email"])), "new_password": NEW_PW}).status_code == 204
    )
    assert login(client, str(b["email"]), NEW_PW).status_code == 200  # type: ignore[attr-defined]


def test_user_is_notified_and_audit_holds_no_secrets(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    client.post(REQ, json={"email": acct["email"]})
    tok = token_for(admin, str(acct["email"]))
    client.post(CONF, json={"token": tok, "new_password": NEW_PW})
    assert (
        count(
            admin,
            "SELECT count(*) FROM email_outbox WHERE to_address = %s AND template = 'password_changed'",
            acct["email"],
        )
        == 1
    )
    dump = "\n".join(str(r[0]) for r in admin.execute("SELECT detail::text || entity || action FROM audit_events"))
    assert NEW_PW not in dump and tok not in dump
    actions = {r[0] for r in admin.execute("SELECT action FROM audit_events")}
    assert {"auth.password.reset.request", "auth.password.reset"} <= actions


def test_confirm_guessing_from_one_ip_is_throttled(client: TestClient) -> None:  # noqa: F811
    codes = [client.post(CONF, json={"token": f"{i:043d}", "new_password": NEW_PW}).status_code for i in range(23)]
    assert codes[:20] == [400] * 20 and codes[20] == 429


# ---------------------------------------------------------------- change while signed in
CHG = "/api/v1/auth/password/change"


def test_change_requires_the_current_password_and_csrf(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    r = login(client, str(acct["email"]))
    body = {"current_password": PASSWORD, "new_password": NEW_PW}
    assert client.post(CHG, json=body).status_code == 403  # no CSRF header
    bad = client.post(CHG, json={**body, "current_password": "not-my-password-1"}, headers=hdr(r))
    assert bad.status_code == 401 and bad.json()["code"] == "invalid_credentials"
    assert login(client, str(acct["email"]), PASSWORD).status_code == 200  # type: ignore[attr-defined]  # nothing changed


def test_change_signs_out_other_devices_but_keeps_this_one(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    other = TestClient(client.app, client=("127.0.0.1", 50021), raise_server_exceptions=False)
    login(other, str(acct["email"]))
    r = login(client, str(acct["email"]))
    ok = client.post(CHG, json={"current_password": PASSWORD, "new_password": NEW_PW}, headers=hdr(r))
    assert ok.status_code == 200
    assert client.get("/api/v1/me").status_code == 200  # this device continues on a fresh session
    assert other.get("/api/v1/me").status_code == 401  # the other device is signed out
    assert login(client, str(acct["email"]), NEW_PW).status_code == 200  # type: ignore[attr-defined]
    assert (
        count(
            admin,
            "SELECT count(*) FROM email_outbox WHERE to_address = %s AND template = 'password_changed'",
            acct["email"],
        )
        == 1
    )


def test_change_rejects_weak_or_unchanged_passwords(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    r = login(client, str(acct["email"]))
    same = client.post(CHG, json={"current_password": PASSWORD, "new_password": PASSWORD}, headers=hdr(r))
    assert same.status_code == 422 and same.json()["code"] == "same_password"
    weak = client.post(CHG, json={"current_password": PASSWORD, "new_password": "password123"}, headers=hdr(r))
    assert weak.status_code == 422 and weak.json()["code"] == "weak_password"


def test_a_stolen_session_cannot_guess_the_current_password(client: TestClient, admin: psycopg.Connection) -> None:  # noqa: F811
    acct = make_account(admin, "author")
    r = login(client, str(acct["email"]))
    codes = [
        client.post(
            CHG, json={"current_password": f"guess-guess-{i}", "new_password": NEW_PW}, headers=hdr(r)
        ).status_code
        for i in range(7)
    ]
    assert codes[:5] == [401] * 5 and codes[5] == 429
    ok = client.post(CHG, json={"current_password": PASSWORD, "new_password": NEW_PW}, headers=hdr(r))
    assert ok.status_code == 429  # even the right password is refused while locked
