"""user scope proof artifacts

Revision ID: 20260510_000011
Revises: 20260510_000010
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260510_000011"
down_revision = "20260510_000010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "proofs" not in tables:
        return

    columns = {str(c.get("name") or "") for c in inspector.get_columns("proofs")}
    if "user_id" not in columns:
        op.add_column("proofs", sa.Column("user_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            "fk_proofs_user_id",
            "proofs",
            "users",
            ["user_id"],
            ["id"],
        )

    op.execute(
        """
        UPDATE proofs AS p
        SET user_id = a.user_id
        FROM applications AS a
        WHERE p.application_id = a.id
          AND p.user_id IS NULL
          AND a.user_id IS NOT NULL
        """
    )

    inspector = inspect(bind)
    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("proofs")}
    if "idx_proofs_user_job" not in indexes:
        op.create_index(
            "idx_proofs_user_job",
            "proofs",
            ["user_id", "job_id"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "proofs" not in tables:
        return

    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes("proofs")}
    if "idx_proofs_user_job" in indexes:
        op.drop_index("idx_proofs_user_job", table_name="proofs")

    foreign_keys = {str(fk.get("name") or "") for fk in inspector.get_foreign_keys("proofs")}
    if "fk_proofs_user_id" in foreign_keys:
        op.drop_constraint("fk_proofs_user_id", "proofs", type_="foreignkey")

    columns = {str(c.get("name") or "") for c in inspector.get_columns("proofs")}
    if "user_id" in columns:
        op.drop_column("proofs", "user_id")
