"""user scoped job scoring

Revision ID: 20260426_000009
Revises: 20260426_000008
Create Date: 2026-04-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260426_000009"
down_revision = "20260426_000008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_jobs",
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "user_jobs",
        sa.Column("is_excluded", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        UPDATE user_jobs AS uj
        SET score = COALESCE(j.score, 0),
            is_excluded = COALESCE(j.is_excluded, 0)
        FROM jobs AS j
        WHERE j.id = uj.job_id
        """
    )
    op.alter_column("user_jobs", "score", server_default=None)
    op.alter_column("user_jobs", "is_excluded", server_default=None)


def downgrade() -> None:
    op.drop_column("user_jobs", "is_excluded")
    op.drop_column("user_jobs", "score")
