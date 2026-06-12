"""candidate document public proof links

Revision ID: 20260608_000022
Revises: 20260605_000021
Create Date: 2026-06-08
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260608_000022"
down_revision = "20260605_000021"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    inspector = inspect(op.get_bind())
    if table_name not in set(inspector.get_table_names()):
        return set()
    return {str(row.get("name") or "") for row in inspector.get_columns(table_name)}


def upgrade() -> None:
    if "public_link" not in _columns("candidate_documents"):
        op.add_column("candidate_documents", sa.Column("public_link", sa.Text(), nullable=True))


def downgrade() -> None:
    pass
