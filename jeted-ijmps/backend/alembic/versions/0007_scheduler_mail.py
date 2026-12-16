"""B5 scheduler and mail: the outbox becomes a reliable queue, the reminder ladder becomes idempotent, jobs leave a trail.

* email_outbox: retry schedule, a short claim (so two workers never send the same row), last error, and a rule that a
  message that has been sent or has bounced no longer carries its body (it may contain a one-time link).
* reminders_sent: `delivered` tells a reminder that was sent from a ladder step that was skipped on catch-up (a worker that
  was down must not send five e-mails at once).
* users.email_bounced_at: a hard bounce suppresses further mail to that address until an administrator clears it.
* job_runs: what ran, when, with what result (for operations; contains no personal data).

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE email_outbox
      ADD COLUMN next_attempt_at timestamptz NOT NULL DEFAULT now(),
      ADD COLUMN claimed_until timestamptz,
      ADD COLUMN last_error text;
    ALTER TABLE email_outbox
      ADD CONSTRAINT outbox_sent_has_time CHECK (status <> 'sent' OR sent_at IS NOT NULL),
      ADD CONSTRAINT outbox_bounced_has_time CHECK (status <> 'bounced' OR bounced_at IS NOT NULL),
      ADD CONSTRAINT outbox_error_bounded CHECK (length(last_error) <= 500),
      ADD CONSTRAINT outbox_spent_has_no_body CHECK (status NOT IN ('sent', 'bounced') OR body = '');
    CREATE INDEX email_outbox_due ON email_outbox (next_attempt_at, id) WHERE status = 'queued';
    CREATE UNIQUE INDEX email_outbox_provider_id ON email_outbox (provider_message_id) WHERE provider_message_id IS NOT NULL;
    GRANT DELETE ON email_outbox TO jeted_app;         -- retention purge of spent rows (bodies are already blank)

    ALTER TABLE reminders_sent ADD COLUMN delivered boolean NOT NULL DEFAULT true;
    ALTER TABLE users ADD COLUMN email_bounced_at timestamptz;

    CREATE TABLE job_runs (
      id bigserial PRIMARY KEY,
      job text NOT NULL CHECK (job ~ '^[a-z_]{2,40}$'),
      started_at timestamptz NOT NULL DEFAULT now(),
      finished_at timestamptz,
      ok boolean,
      result jsonb NOT NULL DEFAULT '{}',
      error text CHECK (length(error) <= 500),
      CHECK ((finished_at IS NULL) = (ok IS NULL))
    );
    CREATE INDEX job_runs_by_job ON job_runs (job, started_at DESC);
    GRANT SELECT, INSERT, UPDATE, DELETE ON job_runs TO jeted_app;
    GRANT USAGE, SELECT ON SEQUENCE job_runs_id_seq TO jeted_app;
    GRANT SELECT ON job_runs TO jeted_readonly;
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS job_runs;
    ALTER TABLE users DROP COLUMN IF EXISTS email_bounced_at;
    ALTER TABLE reminders_sent DROP COLUMN IF EXISTS delivered;
    REVOKE DELETE ON email_outbox FROM jeted_app;
    DROP INDEX IF EXISTS email_outbox_provider_id;
    DROP INDEX IF EXISTS email_outbox_due;
    ALTER TABLE email_outbox
      DROP CONSTRAINT IF EXISTS outbox_spent_has_no_body, DROP CONSTRAINT IF EXISTS outbox_error_bounded,
      DROP CONSTRAINT IF EXISTS outbox_bounced_has_time, DROP CONSTRAINT IF EXISTS outbox_sent_has_time;
    ALTER TABLE email_outbox
      DROP COLUMN IF EXISTS last_error, DROP COLUMN IF EXISTS claimed_until, DROP COLUMN IF EXISTS next_attempt_at;
    """)
