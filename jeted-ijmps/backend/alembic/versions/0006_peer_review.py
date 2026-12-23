"""B4 peer review: the database enforces the review rules and the identity firewall.

* A review assignment moves only along legal edges (invited -> accepted/declined/expired/cancelled; accepted -> submitted/cancelled);
  who/what/when it is about can never be rewritten.
* A reviewer can never be the submitter, the handling editor or a listed author (checked in the database, not just the API).
* A report is immutable, has the four scores in 1..5, and exists exactly when the assignment is `submitted` (checked at commit).
* An invitation token is tied to its assignment.
* The analytics role cannot read free-text decline/cancel reasons.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE review_assignments
      ADD COLUMN invited_by uuid REFERENCES users(id),
      ADD COLUMN invite_expires_at timestamptz,
      ADD COLUMN cancelled_at timestamptz,
      ADD COLUMN cancel_reason text;
    ALTER TABLE review_assignments
      ADD CONSTRAINT invited_has_expiry CHECK (status <> 'invited' OR invite_expires_at IS NOT NULL),
      ADD CONSTRAINT accepted_has_times CHECK (status NOT IN ('accepted', 'submitted') OR (accepted_at IS NOT NULL AND due_at IS NOT NULL)),
      ADD CONSTRAINT submitted_has_time CHECK (status <> 'submitted' OR submitted_at IS NOT NULL),
      ADD CONSTRAINT declined_has_time CHECK (status <> 'declined' OR responded_at IS NOT NULL),
      ADD CONSTRAINT cancelled_has_time CHECK (status <> 'cancelled' OR cancelled_at IS NOT NULL),
      ADD CONSTRAINT reasons_bounded CHECK (length(decline_reason) <= 1000 AND length(cancel_reason) <= 1000);
    CREATE INDEX review_assignments_by_reviewer ON review_assignments (reviewer_id, status);
    CREATE INDEX review_assignments_by_manuscript ON review_assignments (manuscript_id, round);

    ALTER TABLE email_tokens ADD COLUMN assignment_id uuid REFERENCES review_assignments(id);
    ALTER TABLE email_tokens ADD CONSTRAINT review_token_has_assignment
      CHECK ((purpose = 'review_invite') = (assignment_id IS NOT NULL));
    CREATE INDEX email_tokens_by_assignment ON email_tokens (assignment_id) WHERE assignment_id IS NOT NULL;

    -- ---------- the legal life of an assignment ----------
    CREATE FUNCTION review_assignment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF (NEW.manuscript_id, NEW.reviewer_id, NEW.round, NEW.invited_at, NEW.invited_by)
         IS DISTINCT FROM (OLD.manuscript_id, OLD.reviewer_id, OLD.round, OLD.invited_at, OLD.invited_by) THEN
        RAISE EXCEPTION 'a review assignment cannot be re-pointed at another manuscript, reviewer or round' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
           (OLD.status = 'invited'  AND NEW.status IN ('accepted', 'declined', 'expired', 'cancelled'))
        OR (OLD.status = 'accepted' AND NEW.status IN ('submitted', 'cancelled'))
      ) THEN
        RAISE EXCEPTION 'illegal review status change % -> %', OLD.status, NEW.status USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER review_assignment_guard BEFORE UPDATE ON review_assignments
      FOR EACH ROW EXECUTE FUNCTION review_assignment_guard();

    CREATE FUNCTION review_assignment_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE m record; u record;
    BEGIN
      IF NEW.status <> 'invited' THEN
        RAISE EXCEPTION 'a review assignment starts as invited' USING ERRCODE = 'check_violation';
      END IF;
      SELECT submitter_id, handling_editor_id INTO m FROM manuscripts WHERE id = NEW.manuscript_id;
      IF NEW.reviewer_id = m.submitter_id OR NEW.reviewer_id = m.handling_editor_id THEN
        RAISE EXCEPTION 'a submitter or handling editor cannot review their own manuscript' USING ERRCODE = 'check_violation';
      END IF;
      SELECT lower(email::text) AS email, orcid INTO u FROM users WHERE id = NEW.reviewer_id;
      IF EXISTS (SELECT 1 FROM manuscript_authors a WHERE a.manuscript_id = NEW.manuscript_id
                 AND ((a.email IS NOT NULL AND lower(a.email::text) = u.email) OR (a.orcid IS NOT NULL AND a.orcid = u.orcid))) THEN
        RAISE EXCEPTION 'a listed author cannot review their own manuscript' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER review_assignment_insert_guard BEFORE INSERT ON review_assignments
      FOR EACH ROW EXECUTE FUNCTION review_assignment_insert_guard();

    -- ---------- reports ----------
    CREATE FUNCTION review_scores_valid(s jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
      SELECT CASE WHEN jsonb_typeof(s) IS DISTINCT FROM 'object' THEN false ELSE
               (SELECT count(*) FROM jsonb_object_keys(s)) = 4
               AND s ?& ARRAY['originality', 'methodology', 'significance', 'clarity']
               AND (SELECT bool_and(jsonb_typeof(e.value) = 'number' AND e.value::text ~ '^[1-5]$') FROM jsonb_each(s) AS e)
             END
    $$;
    ALTER TABLE review_reports
      ADD CONSTRAINT report_scores_valid CHECK (review_scores_valid(scores)),
      ADD CONSTRAINT report_comment_real CHECK (length(btrim(comments_to_author)) >= 20 AND length(comments_to_author) <= 20000),
      ADD CONSTRAINT report_editor_note_bounded CHECK (comments_to_editor IS NULL OR length(comments_to_editor) <= 10000);
    CREATE TRIGGER review_reports_immutable BEFORE UPDATE OR DELETE ON review_reports
      FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

    -- A report exists exactly when its assignment is 'submitted' (judged at commit, so the two are written together).
    CREATE FUNCTION assignment_report_consistent() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.status = 'submitted' AND NOT EXISTS (SELECT 1 FROM review_reports WHERE assignment_id = NEW.id) THEN
        RAISE EXCEPTION 'review assignment % is submitted but has no report', NEW.id USING ERRCODE = 'check_violation';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER assignment_report_consistent AFTER INSERT OR UPDATE OF status ON review_assignments
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assignment_report_consistent();

    CREATE FUNCTION report_assignment_consistent() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM review_assignments WHERE id = NEW.assignment_id AND status = 'submitted') THEN
        RAISE EXCEPTION 'a report can only exist for a submitted assignment' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER report_assignment_consistent AFTER INSERT ON review_reports
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION report_assignment_consistent();

    -- The analytics role keeps seeing process data, never the free-text reasons.
    REVOKE SELECT ON review_assignments FROM jeted_readonly;
    GRANT SELECT (id, manuscript_id, round, reviewer_id, status, invited_at, accepted_at, responded_at, due_at,
                  submitted_at, invited_by, invite_expires_at, cancelled_at) ON review_assignments TO jeted_readonly;
    """)


def downgrade() -> None:
    op.execute("""
    REVOKE SELECT (id, manuscript_id, round, reviewer_id, status, invited_at, accepted_at, responded_at, due_at,
                   submitted_at, invited_by, invite_expires_at, cancelled_at) ON review_assignments FROM jeted_readonly;
    GRANT SELECT ON review_assignments TO jeted_readonly;
    DROP TRIGGER IF EXISTS report_assignment_consistent ON review_reports;
    DROP FUNCTION IF EXISTS report_assignment_consistent();
    DROP TRIGGER IF EXISTS assignment_report_consistent ON review_assignments;
    DROP FUNCTION IF EXISTS assignment_report_consistent();
    DROP TRIGGER IF EXISTS review_reports_immutable ON review_reports;
    ALTER TABLE review_reports DROP CONSTRAINT IF EXISTS report_scores_valid,
                               DROP CONSTRAINT IF EXISTS report_comment_real,
                               DROP CONSTRAINT IF EXISTS report_editor_note_bounded;
    DROP FUNCTION IF EXISTS review_scores_valid(jsonb);
    DROP TRIGGER IF EXISTS review_assignment_insert_guard ON review_assignments;
    DROP FUNCTION IF EXISTS review_assignment_insert_guard();
    DROP TRIGGER IF EXISTS review_assignment_guard ON review_assignments;
    DROP FUNCTION IF EXISTS review_assignment_guard();
    DROP INDEX IF EXISTS email_tokens_by_assignment;
    ALTER TABLE email_tokens DROP CONSTRAINT IF EXISTS review_token_has_assignment;
    ALTER TABLE email_tokens DROP COLUMN IF EXISTS assignment_id;
    DROP INDEX IF EXISTS review_assignments_by_manuscript, review_assignments_by_reviewer;
    ALTER TABLE review_assignments
      DROP CONSTRAINT IF EXISTS reasons_bounded, DROP CONSTRAINT IF EXISTS cancelled_has_time,
      DROP CONSTRAINT IF EXISTS declined_has_time, DROP CONSTRAINT IF EXISTS submitted_has_time,
      DROP CONSTRAINT IF EXISTS accepted_has_times, DROP CONSTRAINT IF EXISTS invited_has_expiry;
    ALTER TABLE review_assignments
      DROP COLUMN IF EXISTS cancel_reason, DROP COLUMN IF EXISTS cancelled_at,
      DROP COLUMN IF EXISTS invite_expires_at, DROP COLUMN IF EXISTS invited_by;
    """)
