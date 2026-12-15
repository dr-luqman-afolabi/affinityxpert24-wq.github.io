"""Least-privilege database roles and grants (PRD §11 / backend plan §5.3).

jeted_app      the application: no DDL; cannot UPDATE or DELETE the audit trail or timeline.
jeted_readonly analytics/reporting: aggregates only, no credentials, no reviewer comments.
Roles are NOLOGIN here; operations grants LOGIN + a secret from the secret manager (never in git).

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'jeted_app') THEN CREATE ROLE jeted_app NOLOGIN; END IF;
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'jeted_readonly') THEN CREATE ROLE jeted_readonly NOLOGIN; END IF;
    END $$;
    GRANT USAGE ON SCHEMA public TO jeted_app, jeted_readonly;
    GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO jeted_app;
    REVOKE UPDATE ON audit_events, timeline_events FROM jeted_app;
    GRANT DELETE ON manuscript_authors, email_tokens, notifications TO jeted_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO jeted_app;
    GRANT EXECUTE ON FUNCTION next_tracking_no(uuid, int), verify_audit_chain() TO jeted_app;
    GRANT SELECT ON journals, manuscripts, timeline_events, review_assignments, issues, articles,
                    deadline_extensions, reminders_sent TO jeted_readonly;
    """)


def downgrade() -> None:
    # Roles are cluster-wide; we revoke privileges but leave the roles in place (other databases may use them).
    op.execute("""
    REVOKE ALL ON ALL TABLES IN SCHEMA public FROM jeted_app, jeted_readonly;
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM jeted_app;
    REVOKE EXECUTE ON FUNCTION next_tracking_no(uuid, int), verify_audit_chain() FROM jeted_app;
    REVOKE USAGE ON SCHEMA public FROM jeted_app, jeted_readonly;
    """)
