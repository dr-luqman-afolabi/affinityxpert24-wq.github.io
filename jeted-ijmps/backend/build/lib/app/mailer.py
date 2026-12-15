"""Outgoing mail goes to the email_outbox table; a worker (B5) sends it. Nothing is sent from request handlers.

NOTE: verification/reset links live in the body until sent. The B5 worker must blank `body` after sending, and tokens are
short-lived and single-use, which bounds the exposure of anyone able to read the outbox.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text


def queue_email(
    conn: Connection, *, to_address: str, to_user_id: uuid.UUID | None, template: str, subject: str, body: str
) -> None:
    conn.execute(
        text("INSERT INTO email_outbox (to_user_id, to_address, template, subject, body) VALUES (:u, :a, :t, :s, :b)"),
        {"u": to_user_id, "a": to_address, "t": template, "s": subject, "b": body},
    )
