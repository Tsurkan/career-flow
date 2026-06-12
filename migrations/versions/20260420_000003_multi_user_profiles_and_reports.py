"""multi-user profiles and report ownership

Revision ID: 20260420_000003
Revises: 20260419_000002
Create Date: 2026-04-20 09:35:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = "20260420_000003"
down_revision = "20260419_000002"
branch_labels = None
depends_on = None


DEFAULT_PRIMARY_NAME = "Candidate User"
DEFAULT_PRIMARY_AKTENZEICHEN = "DEMO-CASE-001"
DEFAULT_SECONDARY_NAME = "Second User"
DEFAULT_SECONDARY_AKTENZEICHEN = "DEMO-CASE-002"


def _clean(value: object) -> str:
    return str(value or "").strip()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "users" in tables:
        profile_cols = {str(c.get("name") or "") for c in inspector.get_columns("candidate_profile")}
        report_cols = {str(c.get("name") or "") for c in inspector.get_columns("jobcenter_reports")}
        if "user_id" in profile_cols and "user_id" in report_cols:
            return

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("jobcenter_aktenzeichen", sa.String(length=128), nullable=True),
        sa.Column("is_active", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("NOW()")),
    )
    op.add_column("candidate_profile", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("jobcenter_reports", sa.Column("user_id", sa.Integer(), nullable=True))

    op.create_foreign_key(
        "fk_candidate_profile_user_id",
        "candidate_profile",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_jobcenter_reports_user_id",
        "jobcenter_reports",
        "users",
        ["user_id"],
        ["id"],
    )

    first_profile = bind.execute(
        sa.text(
            """
            SELECT id, full_name, jobcenter_aktenzeichen
            FROM candidate_profile
            ORDER BY id ASC
            LIMIT 1
            """
        )
    ).mappings().first()

    primary_name = _clean(first_profile["full_name"] if first_profile else "") or DEFAULT_PRIMARY_NAME
    primary_az = (
        _clean(first_profile["jobcenter_aktenzeichen"] if first_profile else "")
        or DEFAULT_PRIMARY_AKTENZEICHEN
    )

    primary_user_id = bind.execute(
        sa.text(
            """
            INSERT INTO users (name, jobcenter_aktenzeichen, is_active, created_at, updated_at)
            VALUES (:name, :az, 1, NOW(), NOW())
            RETURNING id
            """
        ),
        {"name": primary_name, "az": primary_az},
    ).scalar_one()

    secondary_user_id = bind.execute(
        sa.text(
            """
            INSERT INTO users (name, jobcenter_aktenzeichen, is_active, created_at, updated_at)
            VALUES (:name, :az, 0, NOW(), NOW())
            RETURNING id
            """
        ),
        {"name": DEFAULT_SECONDARY_NAME, "az": DEFAULT_SECONDARY_AKTENZEICHEN},
    ).scalar_one()

    bind.execute(
        sa.text(
            """
            UPDATE candidate_profile
            SET user_id = :primary_user_id
            WHERE user_id IS NULL
            """
        ),
        {"primary_user_id": primary_user_id},
    )

    secondary_profile = bind.execute(
        sa.text(
            """
            SELECT id
            FROM candidate_profile
            WHERE user_id = :secondary_user_id
            LIMIT 1
            """
        ),
        {"secondary_user_id": secondary_user_id},
    ).first()
    if not secondary_profile:
        bind.execute(
            sa.text(
                """
                INSERT INTO candidate_profile (
                    user_id,
                    full_name,
                    jobcenter_aktenzeichen,
                    resume_builder_revision,
                    updated_at
                )
                VALUES (:user_id, :full_name, :az, 0, NOW())
                """
            ),
            {
                "user_id": secondary_user_id,
                "full_name": DEFAULT_SECONDARY_NAME,
                "az": DEFAULT_SECONDARY_AKTENZEICHEN,
            },
        )

    bind.execute(
        sa.text(
            """
            UPDATE jobcenter_reports
            SET user_id = CASE
                WHEN COALESCE(person_name_snapshot, '') = :secondary_name THEN :secondary_user_id
                WHEN COALESCE(jobcenter_aktenzeichen_snapshot, '') = :secondary_az THEN :secondary_user_id
                ELSE :primary_user_id
            END
            WHERE user_id IS NULL
            """
        ),
        {
            "primary_user_id": primary_user_id,
            "secondary_user_id": secondary_user_id,
            "secondary_name": DEFAULT_SECONDARY_NAME,
            "secondary_az": DEFAULT_SECONDARY_AKTENZEICHEN,
        },
    )

    op.alter_column("candidate_profile", "user_id", nullable=False)
    op.create_unique_constraint(
        "uq_candidate_profile_user_id",
        "candidate_profile",
        ["user_id"],
    )

    op.alter_column("jobcenter_reports", "user_id", nullable=False)
    op.create_index(
        "idx_jobcenter_reports_user_id",
        "jobcenter_reports",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "jobcenter_reports" in tables:
        report_cols = {str(c.get("name") or "") for c in inspector.get_columns("jobcenter_reports")}
        if "user_id" in report_cols:
            op.drop_index("idx_jobcenter_reports_user_id", table_name="jobcenter_reports")
            op.alter_column("jobcenter_reports", "user_id", nullable=True)
    if "candidate_profile" in tables:
        profile_cols = {str(c.get("name") or "") for c in inspector.get_columns("candidate_profile")}
        if "user_id" in profile_cols:
            op.drop_constraint("uq_candidate_profile_user_id", "candidate_profile", type_="unique")
            op.alter_column("candidate_profile", "user_id", nullable=True)
    if "jobcenter_reports" in tables:
        op.drop_constraint("fk_jobcenter_reports_user_id", "jobcenter_reports", type_="foreignkey")
    if "candidate_profile" in tables:
        op.drop_constraint("fk_candidate_profile_user_id", "candidate_profile", type_="foreignkey")
    if "jobcenter_reports" in tables:
        report_cols = {str(c.get("name") or "") for c in inspector.get_columns("jobcenter_reports")}
        if "user_id" in report_cols:
            op.drop_column("jobcenter_reports", "user_id")
    if "candidate_profile" in tables:
        profile_cols = {str(c.get("name") or "") for c in inspector.get_columns("candidate_profile")}
        if "user_id" in profile_cols:
            op.drop_column("candidate_profile", "user_id")
    if "users" in tables:
        op.drop_table("users")
