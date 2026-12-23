"""Article type on the manuscript.

`manuscripts.article_type` holds the key of one of the journal's article types (the list is in policy.json, generated from the
prototype). It is nullable so drafts and older rows stay valid; the submission check requires it. The format is enforced here so a
bad value cannot be stored by any route; whether the key is on the journal's list is checked by the application.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE manuscripts
      ADD COLUMN article_type text,
      ADD CONSTRAINT manuscript_article_type_form CHECK (article_type IS NULL OR article_type ~ '^[a-z]+(-[a-z]+)*$');
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE manuscripts DROP CONSTRAINT manuscript_article_type_form, DROP COLUMN article_type;")
