"""Shared pieces for the B5 worker tests: an in-memory mail transport, a tiny SMTP server, and queue/lookup helpers."""

from __future__ import annotations

import socketserver
import threading
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest
from sqlalchemy import Engine

from app.config import Settings
from app.db import make_engine
from app.mailtransport import Outgoing


class MemoryTransport:
    """Records what would have been sent; `behaviour` may raise a MailError to simulate the server."""

    def __init__(self) -> None:
        self.sent: list[Outgoing] = []
        self.behaviour: Callable[[Outgoing], None] | None = None
        self._lock = threading.Lock()

    def send(self, msg: Outgoing) -> str:
        if self.behaviour:
            self.behaviour(msg)
        with self._lock:
            self.sent.append(msg)
        return f"<{msg.outbox_id}-{uuid.uuid4().hex[:8]}@test>"


@pytest.fixture()
def engine(app_url: str) -> Iterator[Engine]:
    e = make_engine(Settings(env="test", database_url=app_url, cookie_secure=False))
    yield e
    e.dispose()


@pytest.fixture()
def mail_settings(app_url: str) -> Settings:
    return Settings(env="test", database_url=app_url, cookie_secure=False, mail_max_attempts=3)


def queue_rows(
    admin: psycopg.Connection, user_id: uuid.UUID, address: str, n: int = 1, body: str = "hello"
) -> list[int]:
    return [
        admin.execute(
            "INSERT INTO email_outbox (to_user_id, to_address, template, subject, body) VALUES (%s,%s,'test','Subject',%s) RETURNING id",
            (user_id, address, body),
        ).fetchone()[0]  # type: ignore[index]
        for _ in range(n)
    ]


def outbox(admin: psycopg.Connection, oid: int) -> dict[str, Any]:
    cur = admin.execute(
        "SELECT status::text, attempts, body, sent_at, bounced_at, provider_message_id, last_error, next_attempt_at, claimed_until "
        "FROM email_outbox WHERE id = %s",
        (oid,),
    )
    return dict(zip([c.name for c in cur.description or []], cur.fetchone() or [], strict=True))


class FakeSmtp:
    """A minimal SMTP server: accepts one command stream per connection, answers RCPT with a scripted code."""

    def __init__(self, rcpt_code: str = "250 ok") -> None:
        self.rcpt_code = rcpt_code
        self.messages: list[str] = []
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                w = lambda s: self.wfile.write((s + "\r\n").encode())
                w("220 fake ESMTP")
                data_mode, buf = False, []
                for raw in self.rfile:
                    line = raw.decode().rstrip("\r\n")
                    if data_mode:
                        if line == ".":
                            outer.messages.append("\n".join(buf))
                            data_mode, buf = False, []
                            w("250 queued")
                        else:
                            buf.append(line)
                        continue
                    cmd = line.split(" ", 1)[0].upper()
                    if cmd in ("EHLO", "HELO"):
                        w("250 fake")
                    elif cmd == "MAIL":
                        w("250 ok")
                    elif cmd == "RCPT":
                        w(outer.rcpt_code)
                    elif cmd == "DATA":
                        w("354 go")
                        data_mode = True
                    elif cmd == "RSET":
                        w("250 ok")
                    elif cmd == "QUIT":
                        w("221 bye")
                        return
                    else:
                        w("250 ok")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
