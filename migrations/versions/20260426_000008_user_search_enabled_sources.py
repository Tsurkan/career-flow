"""user search enabled sources

Revision ID: 20260426_000008
Revises: 20260420_000007
Create Date: 2026-04-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260426_000008"
down_revision = "20260420_000007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_search_settings",
        sa.Column("enabled_sources_csv", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_search_settings", "enabled_sources_csv")
