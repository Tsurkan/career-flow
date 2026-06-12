"""remove obsolete draft suggestion json columns

Revision ID: 20260513_000015
Revises: 20260510_000014
Create Date: 2026-05-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260513_000015"
down_revision = "20260510_000014"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    bind = op.get_bind()
    inspector = inspect(bind)
    if "application_drafts" not in set(inspector.get_table_names()):
        return set()
    return {str(column.get("name") or "") for column in inspector.get_columns("application_drafts")}


def upgrade() -> None:
    columns = _columns()
    for column_name in ("resume_suggestions_json", "letter_suggestions_json"):
        if column_name in columns:
            op.drop_column("application_drafts", column_name)


def downgrade() -> None:
    columns = _columns()
    if "resume_suggestions_json" not in columns:
        op.add_column("application_drafts", sa.Column("resume_suggestions_json", sa.Text(), nullable=True))
    if "letter_suggestions_json" not in columns:
        op.add_column("application_drafts", sa.Column("letter_suggestions_json", sa.Text(), nullable=True))
