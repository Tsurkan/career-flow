"""remove legacy unowned filter profiles

Revision ID: 20260510_000014
Revises: 20260510_000013
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260510_000014"
down_revision = "20260510_000013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "filter_profiles" not in tables:
        return

    columns = {str(c.get("name") or "") for c in inspector.get_columns("filter_profiles")}
    if "user_id" not in columns:
        return

    if "filter_profile_changes" in tables:
        op.execute(
            """
            DELETE FROM filter_profile_changes
            WHERE profile_id IN (
                SELECT id
                FROM filter_profiles
                WHERE user_id IS NULL
            )
            """
        )
    op.execute("DELETE FROM filter_profiles WHERE user_id IS NULL")
    op.alter_column(
        "filter_profiles",
        "user_id",
        existing_type=sa.Integer(),
        nullable=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "filter_profiles" not in tables:
        return
    columns = {str(c.get("name") or "") for c in inspector.get_columns("filter_profiles")}
    if "user_id" in columns:
        op.alter_column(
            "filter_profiles",
            "user_id",
            existing_type=sa.Integer(),
            nullable=True,
        )
