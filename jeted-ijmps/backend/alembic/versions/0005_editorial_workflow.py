"""B3 editorial workflow: the database itself refuses illegal state changes.

* `state_transitions` holds every legal edge of the manuscript state machine (a snapshot of policy.json; a test fails if they drift).
* BEFORE UPDATE guard: a manuscript's state may only change along a listed edge.
* Deferred constraint trigger: a state change must, in the SAME transaction, have its timeline event AND its audit event
  (so "every transition = timeline + audit, atomically" holds even for code that bypasses app.workflow).
* Decisions, correspondence and deadline extensions become append-only records.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

EDGES = """
('DRAFT','SUBMITTED'),
('SUBMITTED','TECHNICAL_CHECK'),
('SUBMITTED','WITHDRAWN'),
('TECHNICAL_CHECK','EDITORIAL_SCREENING'),
('TECHNICAL_CHECK','DRAFT'),
('TECHNICAL_CHECK','WITHDRAWN'),
('EDITORIAL_SCREENING','EDITOR_ASSIGNED'),
('EDITORIAL_SCREENING','REJECTED'),
('EDITORIAL_SCREENING','WITHDRAWN'),
('EDITOR_ASSIGNED','REVIEWERS_INVITED'),
('EDITOR_ASSIGNED','REJECTED'),
('EDITOR_ASSIGNED','WITHDRAWN'),
('REVIEWERS_INVITED','IN_REVIEW'),
('REVIEWERS_INVITED','WITHDRAWN'),
('IN_REVIEW','DECISION_PENDING'),
('IN_REVIEW','WITHDRAWN'),
('DECISION_PENDING','ACCEPTED'),
('DECISION_PENDING','MINOR_REVISION'),
('DECISION_PENDING','MAJOR_REVISION'),
('DECISION_PENDING','REJECTED'),
('DECISION_PENDING','WITHDRAWN'),
('MINOR_REVISION','REVISION_SUBMITTED'),
('MINOR_REVISION','WITHDRAWN'),
('MAJOR_REVISION','REVISION_SUBMITTED'),
('MAJOR_REVISION','WITHDRAWN'),
('REVISION_SUBMITTED','REVIEWERS_INVITED'),
('REVISION_SUBMITTED','DECISION_PENDING'),
('REVISION_SUBMITTED','WITHDRAWN'),
('ACCEPTED','IN_PRODUCTION'),
('IN_PRODUCTION','PROOFING'),
('PROOFING','SCHEDULED'),
('SCHEDULED','PUBLISHED')
"""


def upgrade() -> None:
    op.execute("""
    CREATE TABLE state_transitions (
      from_state ms_state NOT NULL, to_state ms_state NOT NULL,
      PRIMARY KEY (from_state, to_state)
    );
    """)
    values = ",".join(line.strip().rstrip(",") for line in EDGES.strip().splitlines())
    op.execute(f"INSERT INTO state_transitions (from_state, to_state) VALUES {values}")
    op.execute("""
    GRANT SELECT ON state_transitions TO jeted_app, jeted_readonly;
    CREATE TRIGGER state_transitions_immutable BEFORE UPDATE OR DELETE ON state_transitions
      FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

    CREATE FUNCTION manuscript_state_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.state IS DISTINCT FROM OLD.state
         AND NOT EXISTS (SELECT 1 FROM state_transitions WHERE from_state = OLD.state AND to_state = NEW.state) THEN
        RAISE EXCEPTION 'illegal state transition % -> %', OLD.state, NEW.state USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER manuscript_state_guard BEFORE UPDATE OF state ON manuscripts
      FOR EACH ROW EXECUTE FUNCTION manuscript_state_guard();

    CREATE FUNCTION manuscript_state_recorded() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.state IS DISTINCT FROM OLD.state THEN
        IF NOT EXISTS (SELECT 1 FROM timeline_events
                       WHERE manuscript_id = NEW.id AND to_state = NEW.state AND from_state = OLD.state AND at = now()) THEN
          RAISE EXCEPTION 'state change of manuscript % has no timeline event in this transaction', NEW.id USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM audit_events
                       WHERE action = 'state.transition' AND entity = 'manuscript:' || NEW.id::text AND at = now()) THEN
          RAISE EXCEPTION 'state change of manuscript % has no audit event in this transaction', NEW.id USING ERRCODE = 'check_violation';
        END IF;
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER manuscript_state_recorded AFTER UPDATE OF state ON manuscripts
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION manuscript_state_recorded();

    CREATE TABLE revision_responses (            -- the author's point-by-point response to a decision (one per submitted revision)
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
      round int NOT NULL,                        -- the round of the REVISED manuscript
      body text NOT NULL CHECK (length(btrim(body)) >= 20 AND length(body) <= 20000),
      submitted_by uuid NOT NULL REFERENCES users(id),
      submitted_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE (manuscript_id, round)
    );
    GRANT SELECT, INSERT ON revision_responses TO jeted_app;
    GRANT SELECT ON revision_responses TO jeted_readonly;
    CREATE TRIGGER responses_immutable BEFORE UPDATE OR DELETE ON revision_responses FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

    -- Decision letters, correspondence and deadline extensions are records, not drafts.
    CREATE TRIGGER decisions_immutable BEFORE UPDATE OR DELETE ON editorial_decisions FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
    CREATE TRIGGER messages_immutable BEFORE UPDATE OR DELETE ON messages FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
    CREATE TRIGGER extensions_immutable BEFORE UPDATE OR DELETE ON deadline_extensions FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

    ALTER TABLE deadline_extensions ADD CONSTRAINT extension_days_sane CHECK (days BETWEEN 1 AND 60),
                                    ADD CONSTRAINT extension_reason_real CHECK (length(btrim(reason)) >= 3);
    ALTER TABLE messages ADD CONSTRAINT message_not_blank CHECK (length(btrim(body)) > 0 AND length(body) <= 10000);
    ALTER TABLE editorial_decisions ADD CONSTRAINT decision_letter_real CHECK (length(btrim(letter)) >= 20);
    CREATE INDEX messages_by_manuscript ON messages (manuscript_id, sent_at);
    CREATE INDEX decisions_by_manuscript ON editorial_decisions (manuscript_id, decided_at);
    CREATE INDEX extensions_by_manuscript ON deadline_extensions (manuscript_id, item_key);
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX IF EXISTS messages_by_manuscript, decisions_by_manuscript, extensions_by_manuscript;
    ALTER TABLE editorial_decisions DROP CONSTRAINT IF EXISTS decision_letter_real;
    ALTER TABLE messages DROP CONSTRAINT IF EXISTS message_not_blank;
    ALTER TABLE deadline_extensions DROP CONSTRAINT IF EXISTS extension_days_sane, DROP CONSTRAINT IF EXISTS extension_reason_real;
    DROP TRIGGER IF EXISTS extensions_immutable ON deadline_extensions;
    DROP TRIGGER IF EXISTS messages_immutable ON messages;
    DROP TRIGGER IF EXISTS decisions_immutable ON editorial_decisions;
    DROP TRIGGER IF EXISTS manuscript_state_recorded ON manuscripts;
    DROP TRIGGER IF EXISTS manuscript_state_guard ON manuscripts;
    DROP FUNCTION IF EXISTS manuscript_state_recorded();
    DROP FUNCTION IF EXISTS manuscript_state_guard();
    DROP TABLE IF EXISTS revision_responses;
    DROP TABLE IF EXISTS state_transitions;
    """)
