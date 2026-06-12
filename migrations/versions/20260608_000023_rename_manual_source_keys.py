"""rename manual source keys

Revision ID: 20260608_000023
Revises: 20260608_000022
Create Date: 2026-06-08
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260608_000023"
down_revision = "20260608_000022"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in set(inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _has_table("jobs"):
        op.execute(sa.text("UPDATE jobs SET source = 'user_added' WHERE source = 'manual'"))
    if _has_table("job_contacts"):
        op.execute(sa.text("UPDATE job_contacts SET source = 'user_entered' WHERE source = 'manual'"))
    if _has_table("applications"):
        op.execute(sa.text("UPDATE applications SET quelle = 'user_added' WHERE quelle = 'manual'"))


def downgrade() -> None:
    pass
