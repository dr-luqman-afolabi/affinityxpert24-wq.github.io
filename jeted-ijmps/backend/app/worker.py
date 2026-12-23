"""B5 worker: the only place that sends mail and the only place that acts on the clock.

Jobs (each is a plain function taking the engine and an explicit `now`, so tests freeze time and "restart" the worker by
simply calling it again):

  mail        send queued messages (claim with SKIP LOCKED, retry with back-off, hard bounces suppress the address)
  reminders   the deadline ladder: T-3, T, T+1, T+3 (editor), T+7 (Editor-in-Chief) — exactly once per step
  expiry      unanswered reviewer invitations expire; the paper moves on when nobody is left to wait for
  rescan      files left 'pending' because the virus scanner was down are scanned again
  cleanup     purge spent sessions, tokens, throttles, read notifications, delivered mail rows, old job rows

Why the ladder is exactly-once: a reminder is *recorded and queued in one transaction*. The record is the primary key
(manuscript, item, step); a second worker, a restarted worker or a re-run finds the row and does nothing. If the process dies
before commit, neither the record nor the message exists and the next run does both. A worker that was down for days does not
replay every missed step: it sends the latest step only and records the earlier ones as skipped (`delivered = false`).

Nothing here decides anything editorial. It nags, expires and cleans; people decide.
"""

from __future__ import annotations

import logging
import signal
import time
import uuid
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from sqlalchemy import Connection, Engine, text

from app import alerts, audit, publication
from app.config import Settings
from app.filepipeline import rescan_pending
from app.mailer import queue_email
from app.mailtransport import Outgoing, Permanent, Rejected, Temporary, Transport
from app.policy import Policy
from app.routers.editorial import due_items
from app.routers.reviews import _lock_manuscript, reconcile
from app.scan import Scanner
from app.storage import Storage
from app.workflow import notify_user

log = logging.getLogger("jeted.worker")

CLAIM_MINUTES = 5
REMINDER_STATES = (
    "TECHNICAL_CHECK",
    "EDITORIAL_SCREENING",
    "REVIEWERS_INVITED",
    "IN_REVIEW",
    "DECISION_PENDING",
    "MINOR_REVISION",
    "MAJOR_REVISION",
)
SUBJECT_PREFIX = {
    "T-3": "Reminder: ",
    "T": "Due today: ",
    "T+1": "Overdue: ",
    "T+3": "Overdue 3 days (editor notified): ",
    "T+7": "ESCALATION to Editor-in-Chief: ",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def journal_ids(engine: Engine) -> list[uuid.UUID]:
    with engine.connect() as conn:
        return [r[0] for r in conn.execute(text("SELECT id FROM journals ORDER BY created_at, id"))]


@contextmanager
def journal_conn(engine: Engine, journal_id: uuid.UUID) -> Iterator[Connection]:
    """A connection scoped to one journal (row-level security), reset before it goes back to the pool."""
    with engine.connect() as conn:
        conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(journal_id)})
        try:
            yield conn
        finally:
            conn.rollback()
            conn.execute(text("RESET app.journal_id"))
            conn.commit()


# =============================================================================== mail
def record_bounce(
    conn: Connection,
    *,
    outbox_id: int | None = None,
    provider_message_id: str | None = None,
    now: datetime | None = None,
) -> bool:
    """A message could not be delivered. Marks it bounced (body already blank), suppresses the address, tells the user in-app.

    Idempotent: a second report for the same message changes nothing. Returns False when there is nothing to do.
    """
    now = now or utcnow()
    row = conn.execute(
        text(
            "SELECT id, to_user_id, template, status::text AS status FROM email_outbox "
            "WHERE (id = :i OR provider_message_id = :p) FOR UPDATE"
        ),
        {"i": outbox_id, "p": provider_message_id},
    ).first()
    if row is None or row.status == "bounced":
        return False
    conn.execute(
        text(
            "UPDATE email_outbox SET status = 'bounced', bounced_at = :n, body = '', claimed_until = NULL WHERE id = :i"
        ),
        {"n": now, "i": row.id},
    )
    if row.to_user_id is not None:
        conn.execute(
            text("UPDATE users SET email_bounced_at = :n WHERE id = :u AND email_bounced_at IS NULL"),
            {"n": now, "u": row.to_user_id},
        )
        notify_user(
            conn,
            row.to_user_id,
            "A message to your registered e-mail address could not be delivered. Please check the address with the "
            "editorial office; until it is corrected you will only see updates here.",
        )
    audit.record(
        conn,
        action="mail.bounce",
        entity=f"mail:{row.id}",
        actor_id=None,
        actor_role="system",
        detail={"template": row.template},
    )
    return True


def clear_bounce(conn: Connection, email: str) -> bool:
    """An administrator confirms the address works again (CLI)."""
    done = conn.execute(
        text("UPDATE users SET email_bounced_at = NULL WHERE email = :e AND email_bounced_at IS NOT NULL RETURNING id"),
        {"e": email},
    ).first()
    if done:
        audit.record(
            conn,
            action="mail.bounce_cleared",
            entity=f"user:{done.id}",
            actor_id=None,
            actor_role="system",
        )
    return done is not None


def send_mail(
    engine: Engine, transport: Transport, settings: Settings, now: datetime | None = None, batch: int = 25
) -> dict[str, int]:
    now = now or utcnow()
    stats = {"sent": 0, "retried": 0, "failed": 0, "bounced": 0, "suppressed": 0}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "UPDATE email_outbox SET claimed_until = :until, attempts = attempts + 1 WHERE id IN ("
                "  SELECT id FROM email_outbox WHERE status = 'queued' AND next_attempt_at <= :now "
                "  AND (claimed_until IS NULL OR claimed_until <= :now) ORDER BY next_attempt_at, id LIMIT :n "
                "  FOR UPDATE SKIP LOCKED) "
                "RETURNING id, to_user_id, to_address, subject, body, attempts"
            ),
            {"until": now + timedelta(minutes=CLAIM_MINUTES), "now": now, "n": batch},
        ).all()
        conn.commit()
        for r in sorted(rows, key=lambda x: x.id):  # RETURNING has no order; oldest first, deterministically
            bounced_before = conn.execute(
                text("SELECT email_bounced_at IS NOT NULL FROM users WHERE id = :u OR email = :a LIMIT 1"),
                {"u": r.to_user_id, "a": r.to_address},
            ).scalar()
            if bounced_before:
                _fail(conn, r.id, "suppressed: this address bounced before")
                stats["suppressed"] += 1
                continue
            try:
                provider_id = transport.send(Outgoing(r.id, r.to_address, r.subject, r.body))
            except Rejected:
                record_bounce(conn, outbox_id=r.id, now=now)
                conn.commit()
                stats["bounced"] += 1
            except Permanent as e:
                _fail(conn, r.id, str(e))
                stats["failed"] += 1
            except Temporary as e:
                if r.attempts >= settings.mail_max_attempts:
                    _fail(conn, r.id, f"gave up after {r.attempts} attempts: {e}")
                    stats["failed"] += 1
                else:
                    wait = min(2**r.attempts, 60)
                    conn.execute(
                        text(
                            "UPDATE email_outbox SET claimed_until = NULL, next_attempt_at = :t, last_error = :e WHERE id = :i"
                        ),
                        {"t": now + timedelta(minutes=wait), "e": str(e)[:500], "i": r.id},
                    )
                    conn.commit()
                    stats["retried"] += 1
            else:
                conn.execute(
                    text(
                        "UPDATE email_outbox SET status = 'sent', sent_at = :n, body = '', claimed_until = NULL, "
                        "provider_message_id = :p, last_error = NULL WHERE id = :i"
                    ),
                    {"n": now, "p": provider_id, "i": r.id},
                )
                conn.commit()
                stats["sent"] += 1
    return stats


def _fail(conn: Connection, outbox_id: int, reason: str) -> None:
    conn.execute(
        text(
            "UPDATE email_outbox SET status = 'failed', body = '', claimed_until = NULL, last_error = :e WHERE id = :i"
        ),
        {"e": reason[:500], "i": outbox_id},
    )
    conn.commit()


# =============================================================================== reminders
def _eic_ids(conn: Connection, journal_id: uuid.UUID) -> list[uuid.UUID]:
    return [
        r[0]
        for r in conn.execute(
            text(
                "SELECT jr.user_id FROM journal_roles jr JOIN users u ON u.id = jr.user_id "
                "WHERE jr.journal_id = :j AND jr.role = 'eic' AND u.status = 'active' ORDER BY jr.user_id"
            ),
            {"j": journal_id},
        )
    ]


def _recipients(conn: Connection, row: Any, item: dict[str, Any], step: str, eic: list[uuid.UUID]) -> list[uuid.UUID]:
    """Who hears about it at this step (the prototype's ladder): owner, owner, owner, handling editor, Editor-in-Chief."""
    owner = item["owner"]
    editor = [row.handling_editor_id] if row.handling_editor_id else []
    if step == "T+7":
        return eic
    if step == "T+3":
        return editor if owner != "editor" and editor else eic
    if owner == "editor":
        return editor or eic
    if owner == "eic":
        return eic
    if owner == "author":
        return [row.submitter_id]
    reviewer = conn.execute(
        text("SELECT reviewer_id FROM review_assignments WHERE id = :a"), {"a": item["key"].split(":", 1)[1]}
    ).scalar()
    return [reviewer] if reviewer else eic


def _deliver_reminder(
    conn: Connection, row: Any, item: dict[str, Any], step: str, eic: list[uuid.UUID], journal_id: uuid.UUID
) -> int:
    wanted = list(dict.fromkeys(_recipients(conn, row, item, step, eic)))
    users = conn.execute(
        text("SELECT id, email::text AS email FROM users WHERE id = ANY(:ids) AND status = 'active'"), {"ids": wanted}
    ).all()
    due = item["due_at"].strftime("%d %B %Y")
    subject_core = f"{item['label']} — {row.tracking_no}"
    owner_reviewer = item["owner"] == "reviewer"
    for u in users:
        is_the_reviewer = owner_reviewer and step not in ("T+3", "T+7")
        # a reviewer's own reminder carries no manuscript details at all; staff see the tracking number, never a name
        subject = SUBJECT_PREFIX.get(step, "Reminder: ") + (item["label"] if is_the_reviewer else subject_core)
        body = (
            f"Item: {item['label']}\nDue: {due}\nStep: {step}\n\nPlease sign in to the journal system to act on it."
            if is_the_reviewer
            else f"Item: {item['label']}\nManuscript: {row.tracking_no}\nDue: {due}\nStep: {step}\n\n"
            "Please sign in to the journal system to act on it."
        )
        notify_user(conn, u.id, subject)
        queue_email(conn, to_address=u.email, to_user_id=u.id, template="reminder", subject=subject, body=body)
    audit.record(
        conn,
        action="reminder.sent",
        entity=f"manuscript:{row.id}",
        actor_id=None,
        actor_role="system",
        journal_id=journal_id,
        detail={"item": item["key"].split(":", 1)[0], "step": step, "recipients": len(users)},
    )
    return len(users)


def remind_manuscript(
    conn: Connection,
    policy: Policy,
    row: Any,
    base_days: dict[str, int],
    eic: list[uuid.UUID],
    now: datetime,
    journal_id: uuid.UUID,
) -> dict[str, int]:
    """Record + queue every due ladder step for one manuscript. Caller commits (record and message are one transaction)."""
    out = {"reminders": 0, "skipped": 0}
    ladder = sorted(policy.reminder_ladder, key=lambda s: s[1])
    for item in due_items(conn, row, base_days, now):
        passed = [(step, off) for step, off in ladder if now >= item["due_at"] + timedelta(days=off)]
        if not passed:
            continue
        # a new key whenever the due date moves (extension) or the round changes, so those ladders start afresh
        key = f"{item['key']}#r{row.round}#{item['days']}"
        fresh: list[tuple[str, int]] = []
        for step, off in passed:
            hit = conn.execute(
                text(
                    "INSERT INTO reminders_sent (manuscript_id, item_key, ladder_step, delivered, sent_at) "
                    "VALUES (:m, :k, :s, false, :n) ON CONFLICT DO NOTHING RETURNING ladder_step"
                ),
                {"m": row.id, "k": key, "s": step, "n": now},
            ).first()
            if hit:
                fresh.append((step, off))
        if not fresh:
            continue
        step = max(fresh, key=lambda x: x[1])[0]
        conn.execute(
            text(
                "UPDATE reminders_sent SET delivered = true WHERE manuscript_id = :m AND item_key = :k AND ladder_step = :s"
            ),
            {"m": row.id, "k": key, "s": step},
        )
        _deliver_reminder(conn, row, item, step, eic, journal_id)
        out["reminders"] += 1
        out["skipped"] += len(fresh) - 1
    return out


def run_reminders(engine: Engine, policy: Policy, now: datetime | None = None) -> dict[str, int]:
    now = now or utcnow()
    total = {"reminders": 0, "skipped": 0, "errors": 0}
    for jid in journal_ids(engine):
        with journal_conn(engine, jid) as conn:
            settings_json = conn.execute(text("SELECT settings FROM journals WHERE id = :j"), {"j": jid}).scalar() or {}
            base = {
                **policy.default_deadlines_days,
                **{k: int(v) for k, v in (settings_json.get("deadlines") or {}).items()},
            }
            eic = _eic_ids(conn, jid)
            rows = conn.execute(
                text(
                    "SELECT id, tracking_no, state::text AS state_s, round, handling_editor_id, submitter_id, screening, "
                    "received_at, state_entered_at FROM manuscripts WHERE state::text = ANY(:s) ORDER BY id"
                ),
                {"s": list(REMINDER_STATES)},
            ).all()
            for row in rows:
                try:
                    got = remind_manuscript(conn, policy, row, base, eic, now, jid)
                    conn.commit()
                    total["reminders"] += got["reminders"]
                    total["skipped"] += got["skipped"]
                except (
                    Exception
                ):  # one bad manuscript must not stop the others; its record rolled back with its message
                    conn.rollback()
                    conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)})
                    log.exception("reminder failed for manuscript %s", row.id)
                    total["errors"] += 1
    return total


def run_alerts(engine: Engine, settings: Settings, policy: Policy, now: datetime | None = None) -> dict[str, int]:
    """Tell each journal's Editor-in-Chief about alerts that are new since the last pass (see app.alerts)."""
    now = now or utcnow()
    total = {"alerts": 0, "recipients": 0, "errors": 0}
    for jid in journal_ids(engine):
        with journal_conn(engine, jid) as conn:
            try:
                journal = publication.journal_row(conn, jid)
                got = alerts.notify(conn, settings, policy, journal, _eic_ids(conn, jid), now)
                total["alerts"] += got["alerts"]
                total["recipients"] += got["recipients"]
            except Exception:  # one journal's failure must not stop the others
                conn.rollback()
                log.exception("alerts failed for journal %s", jid)
                total["errors"] += 1
    return total


# =============================================================================== expiry, rescan, cleanup
def run_expiry(engine: Engine, policy: Policy, now: datetime | None = None) -> dict[str, int]:
    now = now or utcnow()
    done = {"expired_invitations": 0, "errors": 0}
    for jid in journal_ids(engine):
        with journal_conn(engine, jid) as conn:
            ids = [
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT DISTINCT ra.manuscript_id FROM review_assignments ra JOIN manuscripts m ON m.id = ra.manuscript_id "
                        "WHERE ra.status = 'invited' AND ra.invite_expires_at <= :n AND m.journal_id = :j"
                    ),
                    {"n": now, "j": jid},
                )
            ]
            for mid in ids:
                try:
                    _lock_manuscript(conn, mid)
                    before = conn.execute(
                        text("SELECT count(*) FROM review_assignments WHERE manuscript_id = :m AND status = 'expired'"),
                        {"m": mid},
                    ).scalar_one()
                    reconcile(conn, policy, mid, now=now)
                    after = conn.execute(
                        text("SELECT count(*) FROM review_assignments WHERE manuscript_id = :m AND status = 'expired'"),
                        {"m": mid},
                    ).scalar_one()
                    conn.commit()
                    done["expired_invitations"] += after - before
                except Exception:
                    conn.rollback()
                    conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(jid)})
                    log.exception("expiry failed for manuscript %s", mid)
                    done["errors"] += 1
    return done


def run_rescan(engine: Engine, storage: Storage, scanner: Scanner) -> dict[str, int]:
    total = {"clean": 0, "infected": 0, "pending": 0, "missing": 0}
    for jid in journal_ids(engine):
        with engine.connect() as conn:
            got = rescan_pending(conn, storage, scanner, jid)
            conn.rollback()
            conn.execute(text("RESET app.journal_id"))
            conn.commit()
        for k, v in got.items():
            total[k] += v
    return total


def run_cleanup(engine: Engine, now: datetime | None = None) -> dict[str, int]:
    now = now or utcnow()
    month, week, quarter = now - timedelta(days=30), now - timedelta(days=7), now - timedelta(days=90)
    statements = {
        "sessions": (
            "DELETE FROM sessions WHERE (expires_at < :m) OR (revoked_at IS NOT NULL AND revoked_at < :m)",
            month,
        ),
        "email_tokens": (
            "DELETE FROM email_tokens WHERE expires_at < :m OR (used_at IS NOT NULL AND used_at < :m)",
            week,
        ),
        "login_throttle": (
            "DELETE FROM login_throttle WHERE window_started < :m AND (locked_until IS NULL OR locked_until < :m)",
            now - timedelta(days=1),
        ),
        "notifications": (
            "DELETE FROM notifications WHERE read_at IS NOT NULL AND read_at < :m",
            now - timedelta(days=180),
        ),
        "email_outbox": ("DELETE FROM email_outbox WHERE status <> 'queued' AND queued_at < :m", quarter),
        "job_runs": ("DELETE FROM job_runs WHERE started_at < :m AND job <> 'heartbeat'", now - timedelta(days=60)),
    }
    out: dict[str, int] = {}
    with engine.connect() as conn:
        for name, (sql, cutoff) in statements.items():
            out[name] = conn.execute(text(sql), {"m": cutoff}).rowcount
        conn.commit()
    return out


# =============================================================================== the loop
class Worker:
    """Runs the jobs on their schedules. Every run is protected by a PostgreSQL advisory lock, so any number of workers may
    be started (a second one simply skips what the first is doing) and a crashed one frees its lock by dying."""

    SCHEDULE: ClassVar[dict[str, int]] = {
        "mail": 0,
        "reminders": 300,
        "alerts": 900,
        "expiry": 300,
        "rescan": 120,
        "cleanup": 3600,
    }  # seconds between runs

    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        policy: Policy,
        transport: Transport,
        storage: Storage,
        scanner: Scanner,
    ) -> None:
        self.engine, self.settings, self.policy = engine, settings, policy
        self.transport, self.storage, self.scanner = transport, storage, scanner
        self._last: dict[str, float] = {}
        self._stop = False

    def jobs(self, now: datetime) -> dict[str, Callable[[], dict[str, int]]]:
        return {
            "mail": lambda: send_mail(self.engine, self.transport, self.settings, now),
            "reminders": lambda: run_reminders(self.engine, self.policy, now),
            "alerts": lambda: run_alerts(self.engine, self.settings, self.policy, now),
            "expiry": lambda: run_expiry(self.engine, self.policy, now),
            "rescan": lambda: run_rescan(self.engine, self.storage, self.scanner),
            "cleanup": lambda: run_cleanup(self.engine, now),
        }

    def run_job(self, name: str, now: datetime | None = None) -> dict[str, int] | None:
        """Run one job under its advisory lock. Returns None if another worker holds it. Failures are recorded, not raised."""
        now = now or utcnow()
        key = zlib.crc32(f"jeted-job:{name}".encode())
        with self.engine.connect() as lock:
            if not lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar():
                return None
            try:
                started = utcnow()
                try:
                    result = self.jobs(now)[name]()
                    ok, error = True, None
                except Exception as e:
                    log.exception("job %s failed", name)
                    result, ok, error = {}, False, f"{type(e).__name__}"
                self._record(name, started, ok, result, error)
                return result
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                lock.commit()

    def _record(self, name: str, started: datetime, ok: bool, result: dict[str, int], error: str | None) -> None:
        if ok and not any(result.values()):
            return  # an idle run leaves no row (otherwise the ledger fills with noise)
        import json

        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO job_runs (job, started_at, finished_at, ok, result, error) "
                    "VALUES (:j, :s, now(), :ok, CAST(:r AS jsonb), :e)"
                ),
                {"j": name, "s": started, "ok": ok, "r": json.dumps(result), "e": error},
            )

    def heartbeat(self, now: datetime) -> None:
        with self.engine.begin() as conn:
            hit = conn.execute(
                text("UPDATE job_runs SET started_at = :n, finished_at = :n, ok = true WHERE job = 'heartbeat'"),
                {"n": now},
            ).rowcount
            if not hit:
                conn.execute(
                    text("INSERT INTO job_runs (job, started_at, finished_at, ok) VALUES ('heartbeat', :n, :n, true)"),
                    {"n": now},
                )

    def tick(self, now: datetime | None = None, only: set[str] | None = None, force: bool = False) -> dict[str, Any]:
        """One pass: run every job whose turn has come (all of them with force=True)."""
        now = now or utcnow()
        mono = time.monotonic()
        out: dict[str, Any] = {}
        for name, every in self.SCHEDULE.items():
            if only is not None and name not in only:
                continue
            if not force and name in self._last and mono - self._last[name] < every:
                continue
            self._last[name] = mono
            out[name] = self.run_job(name, now)
        self.heartbeat(now)
        return out

    def stop(self, *_: object) -> None:
        self._stop = True

    def run_forever(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        log.info("worker started")
        while not self._stop:
            self.tick()
            for _ in range(self.settings.worker_interval_seconds):
                if self._stop:
                    break
                time.sleep(1)
        log.info("worker stopped")
