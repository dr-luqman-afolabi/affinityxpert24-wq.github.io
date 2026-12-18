"""B6 production and publication: the database itself refuses to publish what was not approved.

* production_records: one row per manuscript in production (created by a trigger when it enters IN_PRODUCTION):
  which galley the author was asked to approve, and which exact file they approved.
* A manuscript may enter PROOFING only after proofs were sent, and SCHEDULED only after the author approved a clean galley.
* articles: the published record. It is a frozen snapshot (metadata, galley files, issue, DOI): no later edit of the
  manuscript changes what the public sees, a DOI is immutable once set, and an article cannot be deleted.
  An article can only be inserted for a PUBLISHED manuscript, into an open issue of the same journal, with the galley the
  author approved and that is still the newest clean galley.
* A PUBLISHED manuscript must have its article by the end of the transaction (deferred constraint).
* issues: a published issue cannot be reopened, renumbered, or published empty.
* doi_deposits: the generated Crossref XML is frozen; only the outcome (status/response) can change.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM articles) OR EXISTS (SELECT 1 FROM doi_deposits) THEN
        RAISE EXCEPTION 'articles/doi_deposits are not empty: migrate the existing rows by hand first';
      END IF;
    END $$;

    -- ------------------------------------------------------------ issues
    ALTER TABLE issues
      ADD CONSTRAINT issue_numbers_sane CHECK (volume BETWEEN 1 AND 999 AND number BETWEEN 1 AND 999 AND year BETWEEN 2000 AND 2200),
      ADD CONSTRAINT issue_published_has_date CHECK ((status = 'published') = (published_at IS NOT NULL));

    CREATE FUNCTION issue_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'issues cannot be deleted'; END IF;
      IF OLD.status = 'published' AND (NEW.status, NEW.published_at, NEW.volume, NEW.number, NEW.year, NEW.journal_id)
         IS DISTINCT FROM (OLD.status, OLD.published_at, OLD.volume, OLD.number, OLD.year, OLD.journal_id) THEN
        RAISE EXCEPTION 'a published issue cannot be changed or reopened' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status = 'published' AND OLD.status <> 'published'
         AND NOT EXISTS (SELECT 1 FROM articles WHERE issue_id = NEW.id) THEN
        RAISE EXCEPTION 'an issue without articles cannot be published' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER issue_guard BEFORE UPDATE OR DELETE ON issues FOR EACH ROW EXECUTE FUNCTION issue_guard();

    -- ------------------------------------------------------------ production records
    CREATE TABLE production_records (
      manuscript_id uuid PRIMARY KEY REFERENCES manuscripts(id),
      started_at timestamptz NOT NULL DEFAULT now(),
      proofs_sent_at timestamptz,
      proofs_file_id uuid REFERENCES manuscript_files(id),
      approved_at timestamptz,
      approved_by uuid REFERENCES users(id),
      approved_file_id uuid REFERENCES manuscript_files(id),
      CHECK ((proofs_sent_at IS NULL) = (proofs_file_id IS NULL)),
      CHECK ((approved_at IS NULL) = (approved_file_id IS NULL) AND (approved_at IS NULL) = (approved_by IS NULL)),
      CHECK (approved_at IS NULL OR (proofs_file_id IS NOT NULL AND approved_file_id = proofs_file_id))
    );
    GRANT SELECT, INSERT, UPDATE ON production_records TO jeted_app;
    GRANT SELECT ON production_records TO jeted_readonly;

    CREATE FUNCTION production_started() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.state = 'IN_PRODUCTION' AND OLD.state IS DISTINCT FROM NEW.state THEN
        INSERT INTO production_records (manuscript_id) VALUES (NEW.id) ON CONFLICT DO NOTHING;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER production_started AFTER UPDATE OF state ON manuscripts
      FOR EACH ROW EXECUTE FUNCTION production_started();

    CREATE FUNCTION production_gate() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE pr production_records;
    BEGIN
      IF NEW.state IS NOT DISTINCT FROM OLD.state THEN RETURN NEW; END IF;
      IF NEW.state IN ('PROOFING', 'SCHEDULED') THEN
        SELECT * INTO pr FROM production_records WHERE manuscript_id = NEW.id;
        IF NOT FOUND THEN
          RAISE EXCEPTION 'manuscript % has no production record', NEW.id USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.state = 'PROOFING' AND pr.proofs_file_id IS NULL THEN
          RAISE EXCEPTION 'proofs cannot be sent without a galley' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.state = 'SCHEDULED' AND (pr.approved_file_id IS NULL OR NOT EXISTS (
             SELECT 1 FROM manuscript_files f WHERE f.id = pr.approved_file_id AND f.manuscript_id = NEW.id
               AND f.kind::text = 'galley_pdf' AND f.scan = 'clean')) THEN
          RAISE EXCEPTION 'a manuscript cannot be scheduled before the author approved a clean galley' USING ERRCODE = 'check_violation';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER production_gate BEFORE UPDATE OF state ON manuscripts
      FOR EACH ROW EXECUTE FUNCTION production_gate();

    -- ------------------------------------------------------------ articles (the published record)
    ALTER TABLE articles
      ADD COLUMN journal_id uuid REFERENCES journals(id),
      ADD COLUMN article_no int,
      ADD COLUMN metadata jsonb,
      ADD COLUMN galley_pdf_file_id uuid REFERENCES manuscript_files(id),
      ADD COLUMN galley_xml_file_id uuid REFERENCES manuscript_files(id),
      ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
    ALTER TABLE articles
      ALTER COLUMN journal_id SET NOT NULL, ALTER COLUMN article_no SET NOT NULL,
      ALTER COLUMN metadata SET NOT NULL, ALTER COLUMN galley_pdf_file_id SET NOT NULL;
    ALTER TABLE articles
      ADD CONSTRAINT article_no_positive CHECK (article_no >= 1),
      ADD CONSTRAINT article_doi_format CHECK (doi IS NULL OR doi ~ '^10\\.[0-9]{4,9}/[A-Za-z0-9._;()/:-]+$'),
      ADD CONSTRAINT article_metadata_complete CHECK (metadata ?& ARRAY['title', 'abstract', 'authors', 'keywords']
                                                      AND jsonb_typeof(metadata->'authors') = 'array' AND jsonb_array_length(metadata->'authors') >= 1),
      ADD CONSTRAINT article_retraction_has_notice CHECK ((retracted_at IS NULL) = (retraction_notice IS NULL)),
      ADD CONSTRAINT article_pages_format CHECK (pages IS NULL OR pages ~ '^[0-9]{1,5}(-[0-9]{1,5})?$'),
      ADD CONSTRAINT article_slot UNIQUE (issue_id, article_no);
    CREATE INDEX articles_feed ON articles (journal_id, updated_at, id);
    GRANT SELECT, INSERT, UPDATE ON articles TO jeted_app;
    ALTER TABLE articles ENABLE ROW LEVEL SECURITY;
    CREATE POLICY tenant_isolation ON articles USING (journal_id = current_setting('app.journal_id', true)::uuid);

    CREATE FUNCTION article_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE m manuscripts; iss issues; pr production_records;
    BEGIN
      SELECT * INTO m FROM manuscripts WHERE id = NEW.manuscript_id;
      IF m.state <> 'PUBLISHED' THEN
        RAISE EXCEPTION 'an article can only be created for a PUBLISHED manuscript' USING ERRCODE = 'check_violation';
      END IF;
      SELECT * INTO iss FROM issues WHERE id = NEW.issue_id;
      IF iss.journal_id <> m.journal_id OR NEW.journal_id <> m.journal_id THEN
        RAISE EXCEPTION 'issue and manuscript belong to different journals' USING ERRCODE = 'check_violation';
      END IF;
      IF iss.status <> 'in_preparation' THEN
        RAISE EXCEPTION 'articles can only be added to an issue in preparation' USING ERRCODE = 'check_violation';
      END IF;
      SELECT * INTO pr FROM production_records WHERE manuscript_id = NEW.manuscript_id;
      IF NOT FOUND OR pr.approved_file_id IS DISTINCT FROM NEW.galley_pdf_file_id THEN
        RAISE EXCEPTION 'the published galley must be the one the author approved' USING ERRCODE = 'check_violation';
      END IF;
      IF NOT EXISTS (SELECT 1 FROM manuscript_files f WHERE f.id = NEW.galley_pdf_file_id AND f.manuscript_id = NEW.manuscript_id
                       AND f.kind::text = 'galley_pdf' AND f.scan = 'clean') THEN
        RAISE EXCEPTION 'the galley must be a clean PDF galley of this manuscript' USING ERRCODE = 'check_violation';
      END IF;
      IF EXISTS (SELECT 1 FROM manuscript_files f WHERE f.manuscript_id = NEW.manuscript_id AND f.kind::text = 'galley_pdf'
                   AND f.scan = 'clean' AND f.version > (SELECT version FROM manuscript_files WHERE id = NEW.galley_pdf_file_id)) THEN
        RAISE EXCEPTION 'a newer galley exists than the one the author approved' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.galley_xml_file_id IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM manuscript_files f WHERE f.id = NEW.galley_xml_file_id AND f.manuscript_id = NEW.manuscript_id
             AND f.kind::text = 'galley_xml' AND f.scan = 'clean') THEN
        RAISE EXCEPTION 'the XML galley must be a clean XML galley of this manuscript' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER article_insert_guard BEFORE INSERT ON articles FOR EACH ROW EXECUTE FUNCTION article_insert_guard();

    CREATE FUNCTION article_update_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'published articles cannot be deleted (retract them instead)'; END IF;
      IF (NEW.manuscript_id, NEW.issue_id, NEW.journal_id, NEW.article_no, NEW.metadata, NEW.galley_pdf_file_id,
          NEW.galley_xml_file_id, NEW.published_at, NEW.license, NEW.correction_of)
         IS DISTINCT FROM (OLD.manuscript_id, OLD.issue_id, OLD.journal_id, OLD.article_no, OLD.metadata, OLD.galley_pdf_file_id,
          OLD.galley_xml_file_id, OLD.published_at, OLD.license, OLD.correction_of) THEN
        RAISE EXCEPTION 'the published record is immutable' USING ERRCODE = 'check_violation';
      END IF;
      IF OLD.doi IS NOT NULL AND NEW.doi IS DISTINCT FROM OLD.doi THEN
        RAISE EXCEPTION 'a DOI never changes once assigned' USING ERRCODE = 'check_violation';
      END IF;
      IF OLD.retracted_at IS NOT NULL AND (NEW.retracted_at, NEW.retraction_notice) IS DISTINCT FROM (OLD.retracted_at, OLD.retraction_notice) THEN
        RAISE EXCEPTION 'a retraction cannot be withdrawn or edited' USING ERRCODE = 'check_violation';
      END IF;
      NEW.updated_at := now();
      RETURN NEW;
    END $$;
    CREATE TRIGGER article_update_guard BEFORE UPDATE OR DELETE ON articles FOR EACH ROW EXECUTE FUNCTION article_update_guard();

    CREATE FUNCTION published_has_article() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.state = 'PUBLISHED' AND OLD.state IS DISTINCT FROM NEW.state
         AND NOT EXISTS (SELECT 1 FROM articles WHERE manuscript_id = NEW.id) THEN
        RAISE EXCEPTION 'manuscript % is PUBLISHED but has no article record', NEW.id USING ERRCODE = 'check_violation';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER published_has_article AFTER UPDATE OF state ON manuscripts
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION published_has_article();

    -- ------------------------------------------------------------ Crossref deposits
    ALTER TABLE doi_deposits
      ADD COLUMN xml_sha256 char(64),
      ADD CONSTRAINT deposit_status_known CHECK (status IN ('pending', 'submitted', 'succeeded', 'failed'));
    ALTER TABLE doi_deposits ALTER COLUMN xml_sha256 SET NOT NULL;
    CREATE UNIQUE INDEX doi_deposits_one_per_article ON doi_deposits (article_id);
    GRANT SELECT, INSERT, UPDATE ON doi_deposits TO jeted_app;
    GRANT USAGE, SELECT ON SEQUENCE doi_deposits_id_seq TO jeted_app;
    GRANT SELECT ON doi_deposits TO jeted_readonly;

    CREATE FUNCTION deposit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'deposits cannot be deleted'; END IF;
      IF (NEW.article_id, NEW.deposit_xml, NEW.xml_sha256) IS DISTINCT FROM (OLD.article_id, OLD.deposit_xml, OLD.xml_sha256) THEN
        RAISE EXCEPTION 'a generated deposit is immutable; only its outcome can be recorded' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER deposit_guard BEFORE UPDATE OR DELETE ON doi_deposits FOR EACH ROW EXECUTE FUNCTION deposit_guard();
    """)


def downgrade() -> None:
    op.execute("""
    DROP TRIGGER IF EXISTS deposit_guard ON doi_deposits;
    DROP FUNCTION IF EXISTS deposit_guard();
    DROP INDEX IF EXISTS doi_deposits_one_per_article;
    ALTER TABLE doi_deposits DROP CONSTRAINT IF EXISTS deposit_status_known, DROP COLUMN IF EXISTS xml_sha256;
    DROP TRIGGER IF EXISTS published_has_article ON manuscripts;
    DROP FUNCTION IF EXISTS published_has_article();
    DROP TRIGGER IF EXISTS article_update_guard ON articles;
    DROP TRIGGER IF EXISTS article_insert_guard ON articles;
    DROP FUNCTION IF EXISTS article_update_guard();
    DROP FUNCTION IF EXISTS article_insert_guard();
    DROP POLICY IF EXISTS tenant_isolation ON articles;
    ALTER TABLE articles DISABLE ROW LEVEL SECURITY;
    DROP INDEX IF EXISTS articles_feed;
    ALTER TABLE articles
      DROP CONSTRAINT IF EXISTS article_slot, DROP CONSTRAINT IF EXISTS article_pages_format,
      DROP CONSTRAINT IF EXISTS article_retraction_has_notice, DROP CONSTRAINT IF EXISTS article_metadata_complete,
      DROP CONSTRAINT IF EXISTS article_doi_format, DROP CONSTRAINT IF EXISTS article_no_positive;
    ALTER TABLE articles
      DROP COLUMN IF EXISTS updated_at, DROP COLUMN IF EXISTS galley_xml_file_id, DROP COLUMN IF EXISTS galley_pdf_file_id,
      DROP COLUMN IF EXISTS metadata, DROP COLUMN IF EXISTS article_no, DROP COLUMN IF EXISTS journal_id;
    DROP TRIGGER IF EXISTS production_gate ON manuscripts;
    DROP TRIGGER IF EXISTS production_started ON manuscripts;
    DROP FUNCTION IF EXISTS production_gate();
    DROP FUNCTION IF EXISTS production_started();
    DROP TABLE IF EXISTS production_records;
    DROP TRIGGER IF EXISTS issue_guard ON issues;
    DROP FUNCTION IF EXISTS issue_guard();
    ALTER TABLE issues DROP CONSTRAINT IF EXISTS issue_published_has_date, DROP CONSTRAINT IF EXISTS issue_numbers_sane;
    """)
