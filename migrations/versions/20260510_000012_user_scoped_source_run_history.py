"""user scope source run history

Revision ID: 20260510_000012
Revises: 20260510_000011
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260510_000012"
down_revision = "20260510_000011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "source_run_history" not in tables:
        return

    columns = {str(c.get("name") or "") for c in inspector.get_columns("source_run_history")}
    if "user_id" not in columns:
        op.add_column("source_run_history", sa.Column("user_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            "fk_source_run_history_user_id",
            "source_run_history",
            "users",
            ["user_id"],
            ["id"],
        )

    inspector = inspect(bind)
    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("source_run_history")}
    if "idx_source_run_history_user_ok_finished" not in indexes:
        op.create_index(
            "idx_source_run_history_user_ok_finished",
            "source_run_history",
            ["user_id", "ok", "finished_at"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "source_run_history" not in tables:
        return

    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("source_run_history")}
    if "idx_source_run_history_user_ok_finished" in indexes:
        op.drop_index("idx_source_run_history_user_ok_finished", table_name="source_run_history")

    foreign_keys = {str(fk.get("name") or "") for fk in inspector.get_foreign_keys("source_run_history")}
    if "fk_source_run_history_user_id" in foreign_keys:
        op.drop_constraint(
            "fk_source_run_history_user_id",
            "source_run_history",
            type_="foreignkey",
        )

    columns = {str(c.get("name") or "") for c in inspector.get_columns("source_run_history")}
    if "user_id" in columns:
        op.drop_column("source_run_history", "user_id")
