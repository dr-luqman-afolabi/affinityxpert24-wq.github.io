"""B5: the mail queue is reliable. Needs PostgreSQL 16.

Sending happens only in the worker. A message is claimed (so two workers never send the same one), sent, and its body is
blanked (it may hold a one-time link); failures retry with back-off and then stop; an address the server refuses is a hard
bounce and further mail to it is suppressed until an administrator clears it.
"""

from __future__ import annotations

import base64
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import Engine

from app.config import Settings
from app.mailtransport import FileTransport, Outgoing, Permanent, Rejected, SmtpTransport, Temporary
from app.worker import clear_bounce, record_bounce, run_cleanup, send_mail
from tests.helpers import make_account
from tests.workerhelpers import FakeSmtp, MemoryTransport, engine, mail_settings, outbox, queue_rows  # noqa: F401

NOW = datetime.now(UTC) + timedelta(days=400)  # a frozen clock safely after every default the rows were created with


def user(admin: psycopg.Connection) -> tuple[uuid.UUID, str]:
    a = make_account(admin, "author")
    return a["id"], a["email"]  # type: ignore[return-value]


def test_a_queued_message_is_sent_once_and_its_body_is_wiped(
    admin: psycopg.Connection, engine: Engine, mail_settings: Settings
) -> None:
    uid, email = user(admin)
    (oid,) = queue_rows(admin, uid, email, body="https://x/verify?token=SECRET")
    t = MemoryTransport()
    assert send_mail(engine, t, mail_settings, NOW)["sent"] >= 1
    row = outbox(admin, oid)
    assert row["status"] == "sent" and row["body"] == "" and row["sent_at"] and row["provider_message_id"]
    assert [m.body for m in t.sent if m.outbox_id == oid] == ["https://x/verify?token=SECRET"]
    assert send_mail(engine, t, mail_settings, NOW + timedelta(minutes=1))["sent"] == 0  # not again
    assert len([m for m in t.sent if m.outbox_id == oid]) == 1


def test_temporary_failures_back_off_then_give_up(
    admin: psycopg.Connection, engine: Engine, mail_settings: Settings
) -> None:
    uid, email = user(admin)
    (oid,) = queue_rows(admin, uid, email, body="LINK")
    t = MemoryTransport()

    def boom(m: Outgoing) -> None:
        if m.outbox_id == oid:
            raise Temporary("mail server unreachable (OSError)")

    t.behaviour = boom
    clock = NOW
    send_mail(engine, t, mail_settings, clock)
    row = outbox(admin, oid)
    assert (
        row["status"] == "queued" and row["attempts"] == 1 and row["last_error"].startswith("mail server unreachable")
    )
    assert row["next_attempt_at"] == clock + timedelta(minutes=2)  # 2 ** attempts
    send_mail(engine, t, mail_settings, clock + timedelta(minutes=1))  # too early: untouched
    assert outbox(admin, oid)["attempts"] == 1
    clock += timedelta(minutes=3)
    send_mail(engine, t, mail_settings, clock)
    assert outbox(admin, oid)["attempts"] == 2
    clock += timedelta(minutes=10)
    send_mail(engine, t, mail_settings, clock)  # third attempt = mail_max_attempts
    row = outbox(admin, oid)
    assert row["status"] == "failed" and row["body"] == "" and "gave up after 3 attempts" in row["last_error"]
    assert t.sent == []


def test_a_refused_recipient_is_a_hard_bounce_and_the_address_is_suppressed(
    admin: psycopg.Connection, engine: Engine, mail_settings: Settings
) -> None:
    uid, email = user(admin)
    first, second = queue_rows(admin, uid, email, n=2, body="LINK")
    t = MemoryTransport()

    def refuse(m: Outgoing) -> None:
        if m.outbox_id == first:
            raise Rejected("recipient refused by the mail server")

    t.behaviour = refuse
    send_mail(engine, t, mail_settings, NOW)
    assert outbox(admin, first)["status"] == "bounced" and outbox(admin, first)["body"] == ""
    assert admin.execute("SELECT email_bounced_at IS NOT NULL FROM users WHERE id = %s", (uid,)).fetchone()[0]  # type: ignore[index]
    # the user is told in-app, the audit trail has it (without the address), and the sibling message was never sent
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text LIKE '%%could not be delivered%%'", (uid,)
        ).fetchone()[0]
        == 1
    )  # type: ignore[index]
    audit = admin.execute(
        "SELECT detail::text FROM audit_events WHERE action = 'mail.bounce' AND entity = %s", (f"mail:{first}",)
    ).fetchone()
    assert audit is not None and email not in audit[0]
    row = outbox(admin, second)
    assert row["status"] == "failed" and "suppressed" in row["last_error"] and row["body"] == ""
    assert not any(m.outbox_id == second for m in t.sent)


def test_bounce_is_idempotent_and_an_administrator_can_clear_it(admin: psycopg.Connection, engine: Engine) -> None:
    uid, email = user(admin)
    (oid,) = queue_rows(admin, uid, email)
    with engine.begin() as c:
        assert record_bounce(c, outbox_id=oid, now=NOW) is True
    with engine.begin() as c:
        assert record_bounce(c, outbox_id=oid, now=NOW) is False  # second report changes nothing
        assert record_bounce(c, outbox_id=10**9) is False  # unknown message
    assert admin.execute("SELECT count(*) FROM notifications WHERE user_id = %s", (uid,)).fetchone()[0] == 1  # type: ignore[index]
    with engine.begin() as c:
        assert clear_bounce(c, email) is True
        assert clear_bounce(c, email) is False
    assert admin.execute("SELECT email_bounced_at FROM users WHERE id = %s", (uid,)).fetchone()[0] is None  # type: ignore[index]


def test_permanent_errors_and_header_injection_fail_without_retry(
    admin: psycopg.Connection, engine: Engine, mail_settings: Settings, tmp_path: Path
) -> None:
    uid, _email = user(admin)
    (ok,) = queue_rows(admin, uid, "someone@example.org")
    (bad,) = queue_rows(admin, uid, "x@example.org\r\nBcc: evil@example.org")
    s = Settings(env="test", mail_dir=str(tmp_path), mail_max_attempts=3)
    t = FileTransport(s)
    with pytest.raises(Permanent):
        t.send(Outgoing(bad, "x@example.org\r\nBcc: evil@example.org", "s", "b"))
    send_mail(engine, FileTransport(s), mail_settings, NOW)
    assert outbox(admin, bad)["status"] == "failed" and outbox(admin, bad)["attempts"] == 1
    assert outbox(admin, ok)["status"] == "sent"
    assert (tmp_path / f"{ok}.eml").exists() and not (tmp_path / f"{bad}.eml").exists()


def test_two_workers_never_send_the_same_message_twice(
    admin: psycopg.Connection, engine: Engine, mail_settings: Settings
) -> None:
    uid, email = user(admin)
    ids = queue_rows(admin, uid, email, n=40)
    t = MemoryTransport()
    barrier = threading.Barrier(4)

    def work() -> None:
        barrier.wait()
        for _ in range(6):
            send_mail(engine, t, mail_settings, NOW, batch=7)

    threads = [threading.Thread(target=work) for _ in range(4)]
    [x.start() for x in threads]
    [x.join() for x in threads]
    mine = [m.outbox_id for m in t.sent if m.outbox_id in ids]
    assert sorted(mine) == sorted(ids), "every message exactly once"


def test_a_claim_expires_so_a_crashed_worker_does_not_lose_mail(
    admin: psycopg.Connection, engine: Engine, mail_settings: Settings
) -> None:
    uid, email = user(admin)
    (oid,) = queue_rows(admin, uid, email)
    admin.execute(
        "UPDATE email_outbox SET claimed_until = %s WHERE id = %s", (NOW + timedelta(minutes=5), oid)
    )  # a worker took it and died
    t = MemoryTransport()
    send_mail(engine, t, mail_settings, NOW + timedelta(minutes=1))
    assert outbox(admin, oid)["status"] == "queued", "still claimed: left alone"
    send_mail(engine, t, mail_settings, NOW + timedelta(minutes=6))
    assert outbox(admin, oid)["status"] == "sent"


def test_real_smtp_conversation_and_error_classes(admin: psycopg.Connection, tmp_path: Path) -> None:
    ok = FakeSmtp()
    try:
        s = Settings(env="test", smtp_host="127.0.0.1", smtp_port=ok.port, smtp_starttls=False, mail_transport="smtp")
        pid = SmtpTransport(s).send(Outgoing(1, "reader@example.org", "Hello", "Body text"))
        assert pid.startswith("<") and any("Body text" in m and "Subject: Hello" in m for m in ok.messages)
        assert any("From: JETED@uok.ac.rw" in m and "Auto-Submitted: auto-generated" in m for m in ok.messages)
    finally:
        ok.close()
    refusing = FakeSmtp(rcpt_code="550 no such user")
    try:
        s = Settings(
            env="test", smtp_host="127.0.0.1", smtp_port=refusing.port, smtp_starttls=False, mail_transport="smtp"
        )
        with pytest.raises(Rejected):
            SmtpTransport(s).send(Outgoing(2, "ghost@example.org", "Hello", "Body"))
    finally:
        refusing.close()
    busy = FakeSmtp(rcpt_code="451 try again later")
    try:
        s = Settings(env="test", smtp_host="127.0.0.1", smtp_port=busy.port, smtp_starttls=False, mail_transport="smtp")
        with pytest.raises(Temporary):
            SmtpTransport(s).send(Outgoing(3, "slow@example.org", "Hello", "Body"))
    finally:
        busy.close()
    down = Settings(env="test", smtp_host="127.0.0.1", smtp_port=1, smtp_starttls=False, mail_transport="smtp")
    with pytest.raises(Temporary):
        SmtpTransport(down).send(Outgoing(4, "a@example.org", "Hello", "Body"))


def test_production_refuses_to_start_without_real_mail() -> None:
    from pydantic import ValidationError

    secrets = {
        "secret_key": "x" * 40,
        "mfa_key": base64.b64encode(b"k" * 32).decode(),
    }
    with pytest.raises(ValidationError, match="SMTP"):
        Settings(env="production", mail_transport="file", scanner="clamd", **secrets)


def test_cleanup_purges_only_what_is_spent(admin: psycopg.Connection, engine: Engine) -> None:
    uid, email = user(admin)
    old = NOW - timedelta(days=200)
    spent, live = queue_rows(admin, uid, email, n=2)
    admin.execute(
        "UPDATE email_outbox SET status='sent', sent_at = %s, queued_at = %s, body='' WHERE id = %s", (old, old, spent)
    )
    admin.execute(
        "INSERT INTO notifications (user_id, text, read_at, at) VALUES (%s,'old read',%s,%s)", (uid, old, old)
    )
    admin.execute("INSERT INTO notifications (user_id, text, at) VALUES (%s,'old UNREAD',%s)", (uid, old))
    admin.execute(
        "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at) VALUES (%s,%s,'verify_email',%s)",
        (uuid.uuid4().bytes, uid, old),
    )
    done = run_cleanup(engine, NOW)
    assert done["email_outbox"] >= 1 and done["notifications"] >= 1 and done["email_tokens"] >= 1
    assert admin.execute("SELECT count(*) FROM email_outbox WHERE id = %s", (spent,)).fetchone()[0] == 0  # type: ignore[index]
    assert admin.execute("SELECT status::text FROM email_outbox WHERE id = %s", (live,)).fetchone()[0] == "queued"  # type: ignore[index]
    assert (
        admin.execute(
            "SELECT count(*) FROM notifications WHERE user_id = %s AND text = 'old UNREAD'", (uid,)
        ).fetchone()[0]
        == 1
    )  # type: ignore[index]
    assert (
        admin.execute("SELECT count(*) FROM notifications WHERE user_id = %s AND text = 'old read'", (uid,)).fetchone()[
            0
        ]
        == 0
    )  # type: ignore[index]
