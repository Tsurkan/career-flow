"""add user id ownership to filter profiles

Revision ID: 20260510_000013
Revises: 20260510_000012
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260510_000013"
down_revision = "20260510_000012"
branch_labels = None
depends_on = None


def _unique_constraints(inspector, table_name: str) -> list[dict]:
    return list(inspector.get_unique_constraints(table_name) or [])


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "filter_profiles" not in tables:
        return

    columns = {str(c.get("name") or "") for c in inspector.get_columns("filter_profiles")}
    if "user_id" not in columns:
        op.add_column("filter_profiles", sa.Column("user_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            "fk_filter_profiles_user_id",
            "filter_profiles",
            "users",
            ["user_id"],
            ["id"],
        )

    op.execute(
        """
        UPDATE filter_profiles AS fp
        SET user_id = CAST(substring(fp.name FROM 6) AS INTEGER)
        WHERE fp.user_id IS NULL
          AND fp.name ~ '^user:[0-9]+$'
          AND EXISTS (
              SELECT 1
              FROM users AS u
              WHERE u.id = CAST(substring(fp.name FROM 6) AS INTEGER)
          )
        """
    )

    inspector = inspect(bind)
    constraints = _unique_constraints(inspector, "filter_profiles")
    has_user_unique = any(
        [str(col) for col in (constraint.get("column_names") or [])] == ["user_id"]
        for constraint in constraints
    )
    if not has_user_unique:
        op.create_unique_constraint(
            "uq_filter_profiles_user_id",
            "filter_profiles",
            ["user_id"],
        )

    inspector = inspect(bind)
    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("filter_profiles")}
    if "idx_filter_profiles_user_id" not in indexes:
        op.create_index(
            "idx_filter_profiles_user_id",
            "filter_profiles",
            ["user_id"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "filter_profiles" not in tables:
        return

    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("filter_profiles")}
    if "idx_filter_profiles_user_id" in indexes:
        op.drop_index("idx_filter_profiles_user_id", table_name="filter_profiles")

    constraints = _unique_constraints(inspector, "filter_profiles")
    if any(str(c.get("name") or "") == "uq_filter_profiles_user_id" for c in constraints):
        op.drop_constraint("uq_filter_profiles_user_id", "filter_profiles", type_="unique")

    foreign_keys = {str(fk.get("name") or "") for fk in inspector.get_foreign_keys("filter_profiles")}
    if "fk_filter_profiles_user_id" in foreign_keys:
        op.drop_constraint("fk_filter_profiles_user_id", "filter_profiles", type_="foreignkey")

    columns = {str(c.get("name") or "") for c in inspector.get_columns("filter_profiles")}
    if "user_id" in columns:
        op.drop_column("filter_profiles", "user_id")
