"""B7a AI gateway: the database refuses to let manuscript content leave the system, and keeps the AI log honest.

* ai_invocations gains `data_class` (what the call was allowed to see), `result` (a summary — never manuscript text),
  `journal_id`, and the human decision (`accepted_by_human`, `decided_by`, `decided_at`).
* CHECK: an EXTERNAL call may only carry 'none' or 'identifiers_only' (e.g. DOI strings) — never derived or manuscript text.
* Trigger: rows are append-only; the only change allowed is the human's accept/reject decision, once, by someone else's
  hand than the database owner's (jeted_app has column-level UPDATE on the decision columns only); no deletes.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE ai_invocations
      ADD COLUMN data_class text NOT NULL DEFAULT 'derived',
      ADD COLUMN result jsonb,
      ADD COLUMN journal_id uuid REFERENCES journals(id),
      ADD COLUMN decided_by uuid REFERENCES users(id),
      ADD COLUMN decided_at timestamptz;
    ALTER TABLE ai_invocations
      ADD CONSTRAINT ai_data_class_known CHECK (data_class IN ('none', 'identifiers_only', 'derived', 'manuscript_text')),
      ADD CONSTRAINT ai_external_sees_no_content CHECK (NOT external OR data_class IN ('none', 'identifiers_only')),
      ADD CONSTRAINT ai_decision_complete CHECK ((accepted_by_human IS NULL AND decided_at IS NULL AND decided_by IS NULL)
                                                  OR (accepted_by_human IS NOT NULL AND decided_at IS NOT NULL AND decided_by IS NOT NULL));
    UPDATE ai_invocations a SET journal_id = m.journal_id FROM manuscripts m WHERE m.id = a.manuscript_id;
    CREATE INDEX ai_invocations_manuscript ON ai_invocations (manuscript_id, id DESC);

    CREATE FUNCTION ai_invocation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'the AI log cannot be deleted from'; END IF;
      IF (NEW.id, NEW.at, NEW.purpose, NEW.model, NEW.external, NEW.data_class, NEW.manuscript_id, NEW.actor_id, NEW.result, NEW.journal_id)
         IS DISTINCT FROM
         (OLD.id, OLD.at, OLD.purpose, OLD.model, OLD.external, OLD.data_class, OLD.manuscript_id, OLD.actor_id, OLD.result, OLD.journal_id) THEN
        RAISE EXCEPTION 'an AI log entry cannot be changed; only the human decision can be recorded' USING ERRCODE = 'check_violation';
      END IF;
      IF OLD.accepted_by_human IS NOT NULL THEN
        RAISE EXCEPTION 'the human decision on this AI result was already recorded' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER ai_invocation_guard BEFORE UPDATE OR DELETE ON ai_invocations
      FOR EACH ROW EXECUTE FUNCTION ai_invocation_guard();

    REVOKE UPDATE ON ai_invocations FROM jeted_app;
    GRANT UPDATE (accepted_by_human, decided_by, decided_at) ON ai_invocations TO jeted_app;
    """)


def downgrade() -> None:
    op.execute("""
    REVOKE UPDATE (accepted_by_human, decided_by, decided_at) ON ai_invocations FROM jeted_app;
    DROP TRIGGER IF EXISTS ai_invocation_guard ON ai_invocations;
    DROP FUNCTION IF EXISTS ai_invocation_guard();
    DROP INDEX IF EXISTS ai_invocations_manuscript;
    ALTER TABLE ai_invocations
      DROP CONSTRAINT IF EXISTS ai_decision_complete,
      DROP CONSTRAINT IF EXISTS ai_external_sees_no_content,
      DROP CONSTRAINT IF EXISTS ai_data_class_known,
      DROP COLUMN IF EXISTS decided_at, DROP COLUMN IF EXISTS decided_by, DROP COLUMN IF EXISTS journal_id,
      DROP COLUMN IF EXISTS result, DROP COLUMN IF EXISTS data_class;
    GRANT UPDATE ON ai_invocations TO jeted_app;
    """)
