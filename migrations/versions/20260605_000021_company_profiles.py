"""company profiles and aliases

Revision ID: 20260605_000021
Revises: 20260518_000020
Create Date: 2026-06-05
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260605_000021"
down_revision = "20260518_000020"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _indexes(table_name: str) -> set[str]:
    inspector = inspect(op.get_bind())
    if table_name not in _tables():
        return set()
    names = {str(row.get("name") or "") for row in inspector.get_unique_constraints(table_name)}
    names.update(str(row.get("name") or "") for row in inspector.get_indexes(table_name))
    return names


def upgrade() -> None:
    tables = _tables()
    if "company_profiles" not in tables:
        op.create_table(
            "company_profiles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("canonical_name", sa.String(length=255), nullable=False),
            sa.Column("canonical_key", sa.String(length=255), nullable=False),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("user_id", "canonical_key", name="uq_company_profiles_user_key"),
        )
    if "company_aliases" not in tables:
        op.create_table(
            "company_aliases",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("profile_id", sa.Integer(), sa.ForeignKey("company_profiles.id"), nullable=False),
            sa.Column("alias_name", sa.String(length=255), nullable=False),
            sa.Column("alias_key", sa.String(length=255), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("user_id", "alias_key", name="uq_company_aliases_user_key"),
        )
    if "idx_company_aliases_profile_id" not in _indexes("company_aliases"):
        op.create_index("idx_company_aliases_profile_id", "company_aliases", ["profile_id"])


def downgrade() -> None:
    pass
