"""add application channel metadata

Revision ID: 20260515_000017
Revises: 20260513_000016
Create Date: 2026-05-15
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260515_000017"
down_revision = "20260513_000016"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = inspect(bind)
    if table_name not in set(inspector.get_table_names()):
        return set()
    return {str(column.get("name") or "") for column in inspector.get_columns(table_name)}


def _add_metadata_columns(table_name: str) -> None:
    columns = _columns(table_name)
    if "apply_channel" not in columns:
        op.add_column(table_name, sa.Column("apply_channel", sa.String(length=32), nullable=True))
    if "apply_channel_detail" not in columns:
        op.add_column(table_name, sa.Column("apply_channel_detail", sa.String(length=255), nullable=True))
    if "user_note" not in columns:
        op.add_column(table_name, sa.Column("user_note", sa.Text(), nullable=True))


def _drop_metadata_columns(table_name: str) -> None:
    columns = _columns(table_name)
    for column_name in ("user_note", "apply_channel_detail", "apply_channel"):
        if column_name in columns:
            op.drop_column(table_name, column_name)


def upgrade() -> None:
    _add_metadata_columns("application_pipeline")
    _add_metadata_columns("applications")


def downgrade() -> None:
    _drop_metadata_columns("applications")
    _drop_metadata_columns("application_pipeline")
