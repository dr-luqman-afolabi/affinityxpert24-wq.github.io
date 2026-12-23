"""B1 identity: server-side sessions, login throttling, MFA recovery codes, MFA columns.

Sessions live in PostgreSQL (ADR-002) so revocation is transactional and auditable.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE users
      ADD COLUMN mfa_pending_secret_enc bytea,          -- enrolment started, not yet confirmed
      ADD COLUMN mfa_enabled_at timestamptz,
      ADD COLUMN mfa_last_step bigint,                  -- TOTP replay protection: a time-step is accepted once
      ADD COLUMN password_changed_at timestamptz;
    CREATE UNIQUE INDEX users_orcid_verified_uq ON users (orcid) WHERE orcid_verified;

    CREATE TABLE sessions (
      id_hash bytea PRIMARY KEY,                         -- SHA-256 of the cookie token; the token itself is never stored
      user_id uuid NOT NULL REFERENCES users(id),
      created_at timestamptz NOT NULL DEFAULT now(),
      last_seen_at timestamptz NOT NULL DEFAULT now(),
      expires_at timestamptz NOT NULL,                   -- absolute lifetime
      idle_expires_at timestamptz NOT NULL,              -- sliding idle timeout
      mfa_passed boolean NOT NULL DEFAULT false,
      orcid_state_hash bytea,                            -- OAuth state, bound to this session
      revoked_at timestamptz,
      ip inet, user_agent text
    );
    CREATE INDEX sessions_user ON sessions (user_id) WHERE revoked_at IS NULL;

    CREATE TABLE login_throttle (
      key text PRIMARY KEY,                              -- 'email:<sha256>' or 'ip:<addr>' or 'mfa:<user>'
      failures int NOT NULL DEFAULT 0,
      window_started timestamptz NOT NULL DEFAULT now(),
      locked_until timestamptz
    );

    CREATE TABLE recovery_codes (
      user_id uuid NOT NULL REFERENCES users(id),
      code_hash bytea NOT NULL,
      used_at timestamptz,
      PRIMARY KEY (user_id, code_hash)
    );

    GRANT SELECT, INSERT, UPDATE, DELETE ON sessions, login_throttle, recovery_codes TO jeted_app;
    GRANT DELETE ON journal_roles TO jeted_app;        -- role changes by an administrator (audited)
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS recovery_codes, login_throttle, sessions;
    DROP INDEX IF EXISTS users_orcid_verified_uq;
    ALTER TABLE users DROP COLUMN IF EXISTS mfa_pending_secret_enc, DROP COLUMN IF EXISTS mfa_enabled_at, DROP COLUMN IF EXISTS mfa_last_step,
                      DROP COLUMN IF EXISTS password_changed_at;
    """)
