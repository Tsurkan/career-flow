"""add optional ba_branche to user_search_settings

Revision ID: 20260420_000006
Revises: 20260420_000005
Create Date: 2026-04-20 19:10:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260420_000006"
down_revision = "20260420_000005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_search_settings", sa.Column("ba_branche", sa.Integer(), nullable=True))

    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            UPDATE user_search_settings
            SET ba_branche = 11
            WHERE COALESCE(ba_it_100_enabled, 0) = 1
              AND ba_branche IS NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_column("user_search_settings", "ba_branche")
