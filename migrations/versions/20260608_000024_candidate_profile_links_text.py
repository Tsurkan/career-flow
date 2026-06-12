"""Add candidate profile links text."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260608_000024"
down_revision = "20260608_000023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("candidate_profile", sa.Column("links_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("candidate_profile", "links_text")
