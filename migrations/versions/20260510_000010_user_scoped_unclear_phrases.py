"""user scope candidate unclear phrases

Revision ID: 20260510_000010
Revises: 20260426_000009
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260510_000010"
down_revision = "20260426_000009"
branch_labels = None
depends_on = None


def _unique_constraints(inspector, table_name: str) -> list[dict]:
    return list(inspector.get_unique_constraints(table_name) or [])


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "candidate_unclear_phrases" not in tables:
        return

    columns = {str(c.get("name") or "") for c in inspector.get_columns("candidate_unclear_phrases")}
    if "user_id" not in columns:
        op.add_column("candidate_unclear_phrases", sa.Column("user_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            "fk_candidate_unclear_phrases_user_id",
            "candidate_unclear_phrases",
            "users",
            ["user_id"],
            ["id"],
        )

    inspector = inspect(bind)
    for constraint in _unique_constraints(inspector, "candidate_unclear_phrases"):
        name = str(constraint.get("name") or "")
        column_names = [str(col) for col in (constraint.get("column_names") or [])]
        if name and column_names == ["phrase"]:
            op.drop_constraint(name, "candidate_unclear_phrases", type_="unique")

    inspector = inspect(bind)
    has_user_phrase_unique = any(
        [str(col) for col in (constraint.get("column_names") or [])] == ["user_id", "phrase"]
        for constraint in _unique_constraints(inspector, "candidate_unclear_phrases")
    )
    if not has_user_phrase_unique:
        op.create_unique_constraint(
            "uq_candidate_unclear_user_phrase",
            "candidate_unclear_phrases",
            ["user_id", "phrase"],
        )

    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("candidate_unclear_phrases")}
    if "idx_candidate_unclear_user_status" not in indexes:
        op.create_index(
            "idx_candidate_unclear_user_status",
            "candidate_unclear_phrases",
            ["user_id", "status"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "candidate_unclear_phrases" not in tables:
        return

    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("candidate_unclear_phrases")}
    if "idx_candidate_unclear_user_status" in indexes:
        op.drop_index("idx_candidate_unclear_user_status", table_name="candidate_unclear_phrases")

    constraints = _unique_constraints(inspector, "candidate_unclear_phrases")
    if any(str(c.get("name") or "") == "uq_candidate_unclear_user_phrase" for c in constraints):
        op.drop_constraint(
            "uq_candidate_unclear_user_phrase",
            "candidate_unclear_phrases",
            type_="unique",
        )

    op.execute(
        """
        DELETE FROM candidate_unclear_phrases a
        USING candidate_unclear_phrases b
        WHERE a.id > b.id
          AND a.phrase = b.phrase
        """
    )
    op.create_unique_constraint(
        "candidate_unclear_phrases_phrase_key",
        "candidate_unclear_phrases",
        ["phrase"],
    )

    foreign_keys = {str(fk.get("name") or "") for fk in inspector.get_foreign_keys("candidate_unclear_phrases")}
    if "fk_candidate_unclear_phrases_user_id" in foreign_keys:
        op.drop_constraint(
            "fk_candidate_unclear_phrases_user_id",
            "candidate_unclear_phrases",
            type_="foreignkey",
        )

    columns = {str(c.get("name") or "") for c in inspector.get_columns("candidate_unclear_phrases")}
    if "user_id" in columns:
        op.drop_column("candidate_unclear_phrases", "user_id")
