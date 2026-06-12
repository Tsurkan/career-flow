"""add user jobs mapping and per-user search settings

Revision ID: 20260420_000005
Revises: 20260420_000004
Create Date: 2026-04-20 14:20:00
"""

from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260420_000005"
down_revision = "20260420_000004"
branch_labels = None
depends_on = None


def _load_cursor_json(raw: object) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def upgrade() -> None:
    op.create_table(
        "user_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "job_id", name="uq_user_jobs_user_job"),
    )
    op.create_index("idx_user_jobs_user_id", "user_jobs", ["user_id"], unique=False)
    op.create_index("idx_user_jobs_job_id", "user_jobs", ["job_id"], unique=False)

    op.create_table(
        "user_search_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("city", sa.String(length=128), nullable=True),
        sa.Column("radius_km", sa.Integer(), nullable=False),
        sa.Column("keywords", sa.Text(), nullable=True),
        sa.Column("arbeitnow_city_targets_csv", sa.Text(), nullable=True),
        sa.Column("ba_it_100_enabled", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_user_search_settings_user_id"),
    )
    op.create_index(
        "idx_user_search_settings_user_id",
        "user_search_settings",
        ["user_id"],
        unique=False,
    )

    bind = op.get_bind()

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

    for table in ("applications", "application_pipeline", "application_drafts", "job_actions"):
        bind.execute(
            sa.text(
                f"""
                INSERT INTO user_jobs (user_id, job_id, created_at)
                SELECT DISTINCT user_id, job_id, NOW()
                FROM {table}
                WHERE user_id IS NOT NULL
                  AND job_id IS NOT NULL
                ON CONFLICT (user_id, job_id) DO NOTHING
                """
            )
        )

    bind.execute(
        sa.text(
            """
            INSERT INTO user_jobs (user_id, job_id, created_at)
            SELECT :uid, j.id, NOW()
            FROM jobs j
            WHERE NOT EXISTS (
                SELECT 1
                FROM user_jobs uj
                WHERE uj.job_id = j.id
            )
            ON CONFLICT (user_id, job_id) DO NOTHING
            """
        ),
        {"uid": int(primary_user_id)},
    )

    ba_cursor_json = bind.execute(
        sa.text("SELECT cursor_json FROM source_runs WHERE source='ba' LIMIT 1")
    ).scalar()
    arbeitnow_cursor_json = bind.execute(
        sa.text("SELECT cursor_json FROM source_runs WHERE source='arbeitnow' LIMIT 1")
    ).scalar()
    ba_cursor = _load_cursor_json(ba_cursor_json)
    arbeitnow_cursor = _load_cursor_json(arbeitnow_cursor_json)

    base_city = str(ba_cursor.get("city") or "").strip()
    base_radius = 0
    try:
        base_radius = int(ba_cursor.get("radius_km") or 0)
    except Exception:
        base_radius = 0
    base_keywords = str(ba_cursor.get("keywords") or "").strip()
    base_arbeitnow_targets = str(arbeitnow_cursor.get("city_targets_csv") or "").strip()
    base_ba_it = 1 if str(ba_cursor.get("it_100_enabled") or "").strip().lower() in {"1", "true", "yes", "on"} else 0

    rows = bind.execute(sa.text("SELECT id, name FROM users ORDER BY id ASC")).all()
    for row in rows:
        user_id = int(row[0])
        user_name = str(row[1] or "").strip().lower()

        city = base_city
        radius_km = base_radius
        keywords = base_keywords
        arbeitnow_targets = base_arbeitnow_targets
        ba_it_enabled = base_ba_it

        if "nelia" in user_name and "sachno" in user_name:
            city = "Bensheim"
            radius_km = 25
            keywords = ""
            arbeitnow_targets = "Bensheim"
            ba_it_enabled = 0

        bind.execute(
            sa.text(
                """
                INSERT INTO user_search_settings (
                    user_id,
                    city,
                    radius_km,
                    keywords,
                    arbeitnow_city_targets_csv,
                    ba_it_100_enabled,
                    updated_at
                )
                VALUES (
                    :user_id,
                    :city,
                    :radius_km,
                    :keywords,
                    :arbeitnow_city_targets_csv,
                    :ba_it_100_enabled,
                    NOW()
                )
                ON CONFLICT (user_id) DO NOTHING
                """
            ),
            {
                "user_id": user_id,
                "city": city,
                "radius_km": int(radius_km),
                "keywords": keywords,
                "arbeitnow_city_targets_csv": arbeitnow_targets,
                "ba_it_100_enabled": int(ba_it_enabled),
            },
        )


def downgrade() -> None:
    op.drop_index("idx_user_search_settings_user_id", table_name="user_search_settings")
    op.drop_table("user_search_settings")

    op.drop_index("idx_user_jobs_job_id", table_name="user_jobs")
    op.drop_index("idx_user_jobs_user_id", table_name="user_jobs")
    op.drop_table("user_jobs")
