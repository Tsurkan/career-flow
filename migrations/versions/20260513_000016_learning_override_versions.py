"""version candidate learning override decisions

Revision ID: 20260513_000016
Revises: 20260513_000015
Create Date: 2026-05-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260513_000016"
down_revision = "20260513_000015"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    bind = op.get_bind()
    inspector = inspect(bind)
    if "candidate_unclear_phrases" not in set(inspector.get_table_names()):
        return set()
    return {str(column.get("name") or "") for column in inspector.get_columns("candidate_unclear_phrases")}


def upgrade() -> None:
    columns = _columns()
    if "rule_version" not in columns:
        op.add_column(
            "candidate_unclear_phrases",
            sa.Column("rule_version", sa.Integer(), nullable=False, server_default="1"),
        )
    if "decision_source" not in columns:
        op.add_column("candidate_unclear_phrases", sa.Column("decision_source", sa.String(length=64), nullable=True))
    if "decision_author" not in columns:
        op.add_column("candidate_unclear_phrases", sa.Column("decision_author", sa.String(length=128), nullable=True))
    if "decision_note" not in columns:
        op.add_column("candidate_unclear_phrases", sa.Column("decision_note", sa.Text(), nullable=True))


def downgrade() -> None:
    columns = _columns()
    for column_name in ("decision_note", "decision_author", "decision_source", "rule_version"):
        if column_name in columns:
            op.drop_column("candidate_unclear_phrases", column_name)
