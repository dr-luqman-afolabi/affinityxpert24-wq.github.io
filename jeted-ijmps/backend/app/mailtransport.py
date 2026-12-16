"""How a queued message leaves the building. Used only by the worker, never by a request handler.

* `SmtpTransport` — the real thing (STARTTLS + login from settings; the password comes from the secret manager).
* `FileTransport` — development only: writes an .eml file, sends nothing (refused in staging/production by the settings validator).

Errors are sorted into three kinds because the queue treats them differently:
  `Rejected`   the recipient address was refused by the server  -> counts as a hard bounce (address is suppressed)
  `Permanent`  this message can never be sent (malformed, auth/relay refused) -> failed, no retry
  `Temporary`  try again later (network, 4xx)                   -> retry with back-off
"""

from __future__ import annotations

import smtplib
import ssl
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Protocol

from app.config import Settings


class MailError(Exception):
    """Base class. The message is stored (truncated) in the outbox: it must never contain the recipient or the body."""


class Rejected(MailError):
    pass


class Permanent(MailError):
    pass


class Temporary(MailError):
    pass


@dataclass(frozen=True)
class Outgoing:
    outbox_id: int
    to_address: str
    subject: str
    body: str


class Transport(Protocol):
    def send(self, msg: Outgoing) -> str:
        """Hand the message over. Returns the provider message id. Raises Rejected / Permanent / Temporary."""


def _build(settings: Settings, msg: Outgoing) -> tuple[EmailMessage, str]:
    for value in (msg.to_address, msg.subject):
        if "\n" in value or "\r" in value:  # header injection
            raise Permanent("message has a line break in a header")
    m = EmailMessage()
    domain = settings.mail_from.rsplit("@", 1)[-1] or "localhost"
    message_id = make_msgid(idstring=uuid.uuid4().hex[:12], domain=domain)
    m["From"] = settings.mail_from
    m["Reply-To"] = settings.mail_from
    m["To"] = msg.to_address
    m["Subject"] = msg.subject
    m["Message-ID"] = message_id
    m["Auto-Submitted"] = "auto-generated"
    m.set_content(msg.body)
    return m, message_id


class SmtpTransport:
    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def send(self, msg: Outgoing) -> str:
        try:
            m, message_id = _build(self.s, msg)
        except ValueError as e:  # e.g. an address the email package refuses
            raise Permanent("malformed message") from e
        try:
            with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
                if self.s.smtp_starttls:
                    smtp.starttls(context=ssl.create_default_context())
                if self.s.smtp_user:
                    smtp.login(self.s.smtp_user, self.s.smtp_password)
                smtp.send_message(m)
        except smtplib.SMTPRecipientsRefused as e:
            codes = [code for code, _ in e.recipients.values()]
            if codes and all(400 <= c < 500 for c in codes):  # greylisting / mailbox busy: not a bounce, try again
                raise Temporary(f"recipient deferred by the mail server ({codes[0]})") from e
            raise Rejected("recipient refused by the mail server") from e
        except smtplib.SMTPAuthenticationError as e:
            raise Temporary("mail server refused our credentials (operator action needed)") from e
        except smtplib.SMTPResponseException as e:
            kind = Temporary if 400 <= e.smtp_code < 500 else Permanent
            raise kind(f"mail server answered {e.smtp_code}") from e
        except (smtplib.SMTPException, OSError) as e:
            raise Temporary(f"mail server unreachable ({type(e).__name__})") from e
        return message_id


class FileTransport:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.dir = Path(settings.mail_dir)

    def send(self, msg: Outgoing) -> str:
        m, message_id = _build(self.s, msg)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{msg.outbox_id}.eml").write_bytes(bytes(m))
        return message_id


def make_transport(settings: Settings) -> Transport:
    return SmtpTransport(settings) if settings.mail_transport == "smtp" else FileTransport(settings)
