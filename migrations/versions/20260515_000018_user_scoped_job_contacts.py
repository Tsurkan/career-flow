"""user scope job contacts

Revision ID: 20260515_000018
Revises: 20260515_000017
Create Date: 2026-05-15
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260515_000018"
down_revision = "20260515_000017"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = inspect(bind)
    if table_name not in set(inspector.get_table_names()):
        return set()
    return {str(column.get("name") or "") for column in inspector.get_columns(table_name)}


def _constraints(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = inspect(bind)
    if table_name not in set(inspector.get_table_names()):
        return set()
    names = {str(row.get("name") or "") for row in inspector.get_unique_constraints(table_name)}
    names.update(str(row.get("name") or "") for row in inspector.get_indexes(table_name))
    return names


def upgrade() -> None:
    columns = _columns("job_contacts")
    if not columns:
        return
    if "user_id" not in columns:
        op.add_column("job_contacts", sa.Column("user_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            "fk_job_contacts_user_id_users",
            "job_contacts",
            "users",
            ["user_id"],
            ["id"],
        )
    constraints = _constraints("job_contacts")
    if "uq_job_contacts_user_job" not in constraints:
        op.create_unique_constraint("uq_job_contacts_user_job", "job_contacts", ["user_id", "job_id"])


def downgrade() -> None:
    columns = _columns("job_contacts")
    if not columns or "user_id" not in columns:
        return
    constraints = _constraints("job_contacts")
    if "uq_job_contacts_user_job" in constraints:
        op.drop_constraint("uq_job_contacts_user_job", "job_contacts", type_="unique")
    op.drop_constraint("fk_job_contacts_user_id_users", "job_contacts", type_="foreignkey")
    op.drop_column("job_contacts", "user_id")
