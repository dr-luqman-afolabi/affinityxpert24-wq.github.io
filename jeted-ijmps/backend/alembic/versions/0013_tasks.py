"""Assigned tasks: corrective actions with a named person, a due date and a close-out.

A task belongs to one journal, is assigned to one staff user, and may point at an indexing service (`subject`, the service id).
It is `open` until someone closes it as `done` or `cancelled`; a closed task can never be changed again, and no task can be
deleted, so the record of who was asked to do what stays honest. Row-level security keeps each journal's tasks apart.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE tasks (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      journal_id uuid NOT NULL REFERENCES journals(id),
      title text NOT NULL,
      detail text NOT NULL DEFAULT '',
      assignee_id uuid NOT NULL REFERENCES users(id),
      created_by uuid NOT NULL REFERENCES users(id),
      due_on date,
      subject text,
      status text NOT NULL DEFAULT 'open',
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(),
      closed_at timestamptz,
      closed_by uuid REFERENCES users(id),
      closing_note text NOT NULL DEFAULT '',
      CONSTRAINT task_title_real CHECK (length(btrim(title)) BETWEEN 3 AND 200),
      CONSTRAINT task_detail_short CHECK (length(detail) <= 2000),
      CONSTRAINT task_note_short CHECK (length(closing_note) <= 1000),
      CONSTRAINT task_status_known CHECK (status IN ('open', 'done', 'cancelled')),
      CONSTRAINT task_closed_complete CHECK ((status = 'open') = (closed_at IS NULL AND closed_by IS NULL)),
      CONSTRAINT task_subject_form CHECK (subject IS NULL OR subject ~ '^[a-z0-9]+$')
    );
    CREATE INDEX tasks_by_journal ON tasks (journal_id, status, due_on);
    CREATE INDEX tasks_by_assignee ON tasks (assignee_id, status);

    CREATE FUNCTION task_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'tasks cannot be deleted'; END IF;
      IF OLD.status <> 'open' THEN
        RAISE EXCEPTION 'a closed task cannot be changed' USING ERRCODE = 'check_violation';
      END IF;
      IF (NEW.id, NEW.journal_id, NEW.created_by, NEW.created_at) IS DISTINCT FROM (OLD.id, OLD.journal_id, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'a task keeps its journal, its creator and its creation time' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER task_guard BEFORE UPDATE OR DELETE ON tasks FOR EACH ROW EXECUTE FUNCTION task_guard();

    ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
    CREATE POLICY tenant_isolation ON tasks USING (journal_id = current_setting('app.journal_id', true)::uuid);
    GRANT SELECT, INSERT, UPDATE ON tasks TO jeted_app;
    GRANT SELECT ON tasks TO jeted_readonly;
    """)


def downgrade() -> None:
    op.execute("""
    DROP TRIGGER IF EXISTS task_guard ON tasks;
    DROP FUNCTION IF EXISTS task_guard();
    DROP POLICY IF EXISTS tenant_isolation ON tasks;
    DROP TABLE tasks;
    """)
