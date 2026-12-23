"""B2 submission & files: reviewer copies, scan details, autosave versioning, DB-level guarantees for reviewer-visible files.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE file_kind ADD VALUE IF NOT EXISTS 'reviewer_copy'")
    op.execute("""
    ALTER TABLE manuscript_files
      ADD COLUMN derived_from uuid REFERENCES manuscript_files(id),   -- reviewer_copy -> the original it was made from
      ADD COLUMN meta jsonb NOT NULL DEFAULT '{}',                    -- stripping report, page count, etc.
      ADD COLUMN scanned_at timestamptz,
      ADD COLUMN scan_engine text,
      ADD COLUMN scan_detail text;

    ALTER TABLE manuscripts
      ADD COLUMN draft_version int NOT NULL DEFAULT 1,                -- optimistic concurrency for autosave (two tabs)
      ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();

    -- Immutability now also covers the link to the original.
    CREATE OR REPLACE FUNCTION files_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'files cannot be deleted by the application role'; END IF;
      IF (NEW.sha256, NEW.storage_key, NEW.size_bytes, NEW.version, NEW.kind, NEW.derived_from, NEW.manuscript_id)
         IS DISTINCT FROM (OLD.sha256, OLD.storage_key, OLD.size_bytes, OLD.version, OLD.kind, OLD.derived_from, OLD.manuscript_id)
      THEN RAISE EXCEPTION 'file versions are immutable'; END IF;
      RETURN NEW;
    END $$;

    -- The identity firewall for files, enforced by the database: only a clean, derived, anonymised copy may be reviewer-visible.
    ALTER TABLE manuscript_files ADD CONSTRAINT reviewer_visible_only_clean_copies
      CHECK (NOT reviewer_visible OR (kind::text = 'reviewer_copy' AND scan = 'clean' AND derived_from IS NOT NULL));
    ALTER TABLE manuscript_files ADD CONSTRAINT reviewer_copy_needs_original
      CHECK (kind::text <> 'reviewer_copy' OR derived_from IS NOT NULL);
    """)


def downgrade() -> None:
    # Enum values cannot be removed in PostgreSQL; 'reviewer_copy' stays (harmless).
    op.execute("""
    ALTER TABLE manuscript_files DROP CONSTRAINT IF EXISTS reviewer_visible_only_clean_copies,
                                 DROP CONSTRAINT IF EXISTS reviewer_copy_needs_original;
    DELETE FROM manuscript_files WHERE kind::text = 'reviewer_copy';
    ALTER TABLE manuscript_files DROP COLUMN IF EXISTS derived_from, DROP COLUMN IF EXISTS meta, DROP COLUMN IF EXISTS scanned_at,
                                 DROP COLUMN IF EXISTS scan_engine, DROP COLUMN IF EXISTS scan_detail;
    ALTER TABLE manuscripts DROP COLUMN IF EXISTS draft_version, DROP COLUMN IF EXISTS updated_at;
    CREATE OR REPLACE FUNCTION files_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'files cannot be deleted by the application role'; END IF;
      IF (NEW.sha256, NEW.storage_key, NEW.size_bytes, NEW.version, NEW.kind) IS DISTINCT FROM (OLD.sha256, OLD.storage_key, OLD.size_bytes, OLD.version, OLD.kind)
      THEN RAISE EXCEPTION 'file versions are immutable'; END IF;
      RETURN NEW;
    END $$;
    """)
