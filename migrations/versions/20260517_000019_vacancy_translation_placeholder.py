"""vacancy translation placeholder cleanup

Revision ID: 20260517_000019
Revises: 20260515_000018
Create Date: 2026-05-17
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect


revision = "20260517_000019"
down_revision = "20260515_000018"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = inspect(bind)
    if table_name not in set(inspector.get_table_names()):
        return set()
    return {str(column.get("name") or "") for column in inspector.get_columns(table_name)}


def upgrade() -> None:
    if "vacancy_translation_enabled" in _columns("user_search_settings"):
        op.drop_column("user_search_settings", "vacancy_translation_enabled")


def downgrade() -> None:
    pass
