"""add user scope to runtime workflow tables

Revision ID: 20260420_000004
Revises: 20260420_000003
Create Date: 2026-04-20 12:10:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = "20260420_000004"
down_revision = "20260420_000003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    required = ("job_actions", "applications", "application_pipeline", "application_drafts")
    has_all_user_cols = True
    for table_name in required:
        columns = {str(c.get("name") or "") for c in inspector.get_columns(table_name)}
        if "user_id" not in columns:
            has_all_user_cols = False
            break
    if has_all_user_cols:
        return

    op.add_column("job_actions", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("applications", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("application_pipeline", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("application_drafts", sa.Column("user_id", sa.Integer(), nullable=True))

    op.create_foreign_key(
        "fk_job_actions_user_id",
        "job_actions",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_applications_user_id",
        "applications",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_application_pipeline_user_id",
        "application_pipeline",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_application_drafts_user_id",
        "application_drafts",
        "users",
        ["user_id"],
        ["id"],
    )

    primary_user_id = bind.execute(
        sa.text(
            """
            SELECT id
            FROM users
            ORDER BY is_active DESC, id ASC
            LIMIT 1
            """
        )
    ).scalar()
    if primary_user_id is None:
        primary_user_id = 1

    bind.execute(
        sa.text("UPDATE applications SET user_id = :uid WHERE user_id IS NULL"),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text("UPDATE application_pipeline SET user_id = :uid WHERE user_id IS NULL"),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text("UPDATE application_drafts SET user_id = :uid WHERE user_id IS NULL"),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text("UPDATE job_actions SET user_id = :uid WHERE user_id IS NULL"),
        {"uid": int(primary_user_id)},
    )

    op.execute("ALTER TABLE applications DROP CONSTRAINT IF EXISTS applications_job_id_key")
    op.execute("ALTER TABLE application_pipeline DROP CONSTRAINT IF EXISTS application_pipeline_job_id_key")
    op.execute("ALTER TABLE application_drafts DROP CONSTRAINT IF EXISTS application_drafts_job_id_key")

    op.create_unique_constraint(
        "uq_applications_user_job",
        "applications",
        ["user_id", "job_id"],
    )
    op.create_unique_constraint(
        "uq_application_pipeline_user_job",
        "application_pipeline",
        ["user_id", "job_id"],
    )
    op.create_unique_constraint(
        "uq_application_drafts_user_job",
        "application_drafts",
        ["user_id", "job_id"],
    )

    op.create_index("idx_job_actions_user_id", "job_actions", ["user_id"], unique=False)
    op.create_index("idx_applications_user_id", "applications", ["user_id"], unique=False)
    op.create_index("idx_application_pipeline_user_id", "application_pipeline", ["user_id"], unique=False)
    op.create_index("idx_application_drafts_user_id", "application_drafts", ["user_id"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "application_drafts" in tables:
        op.drop_index("idx_application_drafts_user_id", table_name="application_drafts")
    if "application_pipeline" in tables:
        op.drop_index("idx_application_pipeline_user_id", table_name="application_pipeline")
    if "applications" in tables:
        op.drop_index("idx_applications_user_id", table_name="applications")
    if "job_actions" in tables:
        op.drop_index("idx_job_actions_user_id", table_name="job_actions")

    if "application_drafts" in tables:
        op.drop_constraint("uq_application_drafts_user_job", "application_drafts", type_="unique")
    if "application_pipeline" in tables:
        op.drop_constraint("uq_application_pipeline_user_job", "application_pipeline", type_="unique")
    if "applications" in tables:
        op.drop_constraint("uq_applications_user_job", "applications", type_="unique")

    if "application_drafts" in tables:
        op.create_unique_constraint("application_drafts_job_id_key", "application_drafts", ["job_id"])
    if "application_pipeline" in tables:
        op.create_unique_constraint("application_pipeline_job_id_key", "application_pipeline", ["job_id"])
    if "applications" in tables:
        op.create_unique_constraint("applications_job_id_key", "applications", ["job_id"])

    if "application_drafts" in tables:
        op.drop_constraint("fk_application_drafts_user_id", "application_drafts", type_="foreignkey")
    if "application_pipeline" in tables:
        op.drop_constraint("fk_application_pipeline_user_id", "application_pipeline", type_="foreignkey")
    if "applications" in tables:
        op.drop_constraint("fk_applications_user_id", "applications", type_="foreignkey")
    if "job_actions" in tables:
        op.drop_constraint("fk_job_actions_user_id", "job_actions", type_="foreignkey")

    if "application_drafts" in tables:
        op.drop_column("application_drafts", "user_id")
    if "application_pipeline" in tables:
        op.drop_column("application_pipeline", "user_id")
    if "applications" in tables:
        op.drop_column("applications", "user_id")
    if "job_actions" in tables:
        op.drop_column("job_actions", "user_id")
