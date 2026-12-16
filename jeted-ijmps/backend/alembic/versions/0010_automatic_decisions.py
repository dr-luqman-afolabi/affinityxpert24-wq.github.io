"""Automatic decisions: a decision may be issued by the decision rule instead of a named editor.

`editorial_decisions.decided_by` becomes nullable and a new `automatic` flag says who decided. The CHECK keeps the record honest:
a decision is either by a named person (automatic = false, decided_by set) or by the rule (automatic = true, decided_by null),
never both and never neither. Rows stay append-only (trigger from 0005).

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE editorial_decisions
      ALTER COLUMN decided_by DROP NOT NULL,
      ADD COLUMN automatic boolean NOT NULL DEFAULT false,
      ADD CONSTRAINT decision_decider_honest CHECK ((automatic AND decided_by IS NULL) OR (NOT automatic AND decided_by IS NOT NULL));
    """)


def downgrade() -> None:
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM editorial_decisions WHERE automatic) THEN
        RAISE EXCEPTION 'cannot downgrade: automatic decisions exist and the log is append-only';
      END IF;
    END $$;
    ALTER TABLE editorial_decisions
      DROP CONSTRAINT decision_decider_honest,
      DROP COLUMN automatic,
      ALTER COLUMN decided_by SET NOT NULL;
    """)
