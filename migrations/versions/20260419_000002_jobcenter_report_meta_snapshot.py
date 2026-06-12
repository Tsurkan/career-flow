"""jobcenter report meta snapshot fields

Revision ID: 20260419_000002
Revises: 20260417_000001
Create Date: 2026-04-19 22:10:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = "20260419_000002"
down_revision = "20260417_000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {
        str(row.get("name") or "")
        for row in inspect(bind).get_columns("jobcenter_reports")
    }
    if "person_name_snapshot" not in columns:
        op.add_column(
            "jobcenter_reports",
            sa.Column("person_name_snapshot", sa.String(length=255), nullable=True),
        )
    if "jobcenter_aktenzeichen_snapshot" not in columns:
        op.add_column(
            "jobcenter_reports",
            sa.Column("jobcenter_aktenzeichen_snapshot", sa.String(length=128), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {
        str(row.get("name") or "")
        for row in inspect(bind).get_columns("jobcenter_reports")
    }
    if "jobcenter_aktenzeichen_snapshot" in columns:
        op.drop_column("jobcenter_reports", "jobcenter_aktenzeichen_snapshot")
    if "person_name_snapshot" in columns:
        op.drop_column("jobcenter_reports", "person_name_snapshot")
