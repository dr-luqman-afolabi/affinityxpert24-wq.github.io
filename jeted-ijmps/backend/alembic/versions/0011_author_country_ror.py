"""Author country and ROR id.

`manuscript_authors` gains `country` (ISO 3166-1 alpha-2, plus XK) and `ror_id` (bare 9-character id). Both are optional in the
database so that drafts and older rows stay valid; the submission check (app code) requires a country, and the published snapshot
carries both. Formats are enforced here too, so no route can store a malformed value. The country list itself lives in policy.json.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE manuscript_authors
      ADD COLUMN country text,
      ADD COLUMN ror_id text,
      ADD CONSTRAINT author_country_form CHECK (country IS NULL OR country ~ '^[A-Z]{2}$'),
      ADD CONSTRAINT author_ror_form CHECK (ror_id IS NULL OR ror_id ~ '^0[0-9a-hjkmnp-tv-z]{6}[0-9]{2}$');
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE manuscript_authors
      DROP CONSTRAINT author_ror_form, DROP CONSTRAINT author_country_form,
      DROP COLUMN ror_id, DROP COLUMN country;
    """)
