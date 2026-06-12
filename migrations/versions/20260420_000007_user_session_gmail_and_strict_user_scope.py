"""session user scope hardening, gmail per-user settings, and null-user cleanup

Revision ID: 20260420_000007
Revises: 20260420_000006
Create Date: 2026-04-20 22:40:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260420_000007"
down_revision = "20260420_000006"
branch_labels = None
depends_on = None


def _primary_user_id(bind) -> int:
    value = bind.execute(sa.text("SELECT id FROM users ORDER BY id ASC LIMIT 1")).scalar()
    try:
        resolved = int(value or 0)
    except Exception:
        resolved = 0
    if resolved <= 0:
        resolved = 1
    return resolved


def upgrade() -> None:
    bind = op.get_bind()
    primary_user_id = _primary_user_id(bind)

    op.add_column("processed_messages", sa.Column("user_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_processed_messages_user_id",
        "processed_messages",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_index("idx_processed_messages_user_id", "processed_messages", ["user_id"], unique=False)

    # Backfill processed messages to primary user by default.
    bind.execute(
        sa.text(
            """
            UPDATE processed_messages
            SET user_id = :uid
            WHERE user_id IS NULL
            """
        ),
        {"uid": int(primary_user_id)},
    )

    # Replace global unique(gmail_message_id) with per-user unique.
    op.execute("ALTER TABLE processed_messages DROP CONSTRAINT IF EXISTS uq_processed_messages_gmail_message_id")
    op.execute("ALTER TABLE processed_messages DROP CONSTRAINT IF EXISTS processed_messages_gmail_message_id_key")
    op.create_unique_constraint(
        "uq_processed_messages_user_msg",
        "processed_messages",
        ["user_id", "gmail_message_id"],
    )
    op.alter_column("processed_messages", "user_id", nullable=False)

    # User-specific Gmail search settings.
    op.add_column("user_search_settings", sa.Column("gmail_label", sa.String(length=128), nullable=True))
    op.add_column("user_search_settings", sa.Column("gmail_query", sa.Text(), nullable=True))
    op.add_column("user_search_settings", sa.Column("gmail_max_messages", sa.Integer(), nullable=True))
    op.add_column("user_search_settings", sa.Column("gmail_credentials_file", sa.Text(), nullable=True))
    op.add_column("user_search_settings", sa.Column("gmail_token_file", sa.Text(), nullable=True))
    bind.execute(
        sa.text(
            """
            UPDATE user_search_settings
            SET gmail_label = COALESCE(NULLIF(TRIM(gmail_label), ''), 'jobhunt_ingest'),
                gmail_query = COALESCE(gmail_query, ''),
                gmail_max_messages = COALESCE(gmail_max_messages, 50),
                gmail_credentials_file = COALESCE(
                    NULLIF(TRIM(gmail_credentials_file), ''),
                    'data/gmail_credentials_user_' || user_id || '.json'
                ),
                gmail_token_file = COALESCE(
                    NULLIF(TRIM(gmail_token_file), ''),
                    'data/gmail_token_user_' || user_id || '.json'
                )
            """
        )
    )
    op.alter_column("user_search_settings", "gmail_max_messages", nullable=False)

    # Backfill null user rows in runtime tables by job ownership.
    bind.execute(
        sa.text(
            """
            WITH job_owner AS (
                SELECT job_id, MIN(user_id) AS user_id
                FROM user_jobs
                GROUP BY job_id
            )
            UPDATE applications a
            SET user_id = COALESCE(job_owner.user_id, :uid)
            FROM job_owner
            WHERE a.user_id IS NULL
              AND a.job_id = job_owner.job_id
            """
        ),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text(
            """
            UPDATE applications
            SET user_id = :uid
            WHERE user_id IS NULL
            """
        ),
        {"uid": int(primary_user_id)},
    )

    bind.execute(
        sa.text(
            """
            WITH job_owner AS (
                SELECT job_id, MIN(user_id) AS user_id
                FROM user_jobs
                GROUP BY job_id
            )
            UPDATE application_pipeline p
            SET user_id = COALESCE(job_owner.user_id, :uid)
            FROM job_owner
            WHERE p.user_id IS NULL
              AND p.job_id = job_owner.job_id
            """
        ),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text(
            """
            UPDATE application_pipeline
            SET user_id = :uid
            WHERE user_id IS NULL
            """
        ),
        {"uid": int(primary_user_id)},
    )

    bind.execute(
        sa.text(
            """
            WITH job_owner AS (
                SELECT job_id, MIN(user_id) AS user_id
                FROM user_jobs
                GROUP BY job_id
            )
            UPDATE application_drafts d
            SET user_id = COALESCE(job_owner.user_id, :uid)
            FROM job_owner
            WHERE d.user_id IS NULL
              AND d.job_id = job_owner.job_id
            """
        ),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text(
            """
            UPDATE application_drafts
            SET user_id = :uid
            WHERE user_id IS NULL
            """
        ),
        {"uid": int(primary_user_id)},
    )

    bind.execute(
        sa.text(
            """
            WITH job_owner AS (
                SELECT job_id, MIN(user_id) AS user_id
                FROM user_jobs
                GROUP BY job_id
            )
            UPDATE job_actions a
            SET user_id = COALESCE(job_owner.user_id, :uid)
            FROM job_owner
            WHERE a.user_id IS NULL
              AND a.job_id = job_owner.job_id
            """
        ),
        {"uid": int(primary_user_id)},
    )
    bind.execute(
        sa.text(
            """
            UPDATE job_actions
            SET user_id = :uid
            WHERE user_id IS NULL
            """
        ),
        {"uid": int(primary_user_id)},
    )

    bind.execute(
        sa.text(
            """
            UPDATE jobcenter_reports
            SET user_id = :uid
            WHERE user_id IS NULL
            """
        ),
        {"uid": int(primary_user_id)},
    )

    op.alter_column("applications", "user_id", nullable=False)
    op.alter_column("application_pipeline", "user_id", nullable=False)
    op.alter_column("application_drafts", "user_id", nullable=False)
    op.alter_column("job_actions", "user_id", nullable=False)


def downgrade() -> None:
    op.alter_column("job_actions", "user_id", nullable=True)
    op.alter_column("application_drafts", "user_id", nullable=True)
    op.alter_column("application_pipeline", "user_id", nullable=True)
    op.alter_column("applications", "user_id", nullable=True)

    op.alter_column("user_search_settings", "gmail_max_messages", nullable=True)
    op.drop_column("user_search_settings", "gmail_token_file")
    op.drop_column("user_search_settings", "gmail_credentials_file")
    op.drop_column("user_search_settings", "gmail_max_messages")
    op.drop_column("user_search_settings", "gmail_query")
    op.drop_column("user_search_settings", "gmail_label")

    op.drop_constraint("uq_processed_messages_user_msg", "processed_messages", type_="unique")
    op.create_unique_constraint(
        "processed_messages_gmail_message_id_key",
        "processed_messages",
        ["gmail_message_id"],
    )
    op.drop_index("idx_processed_messages_user_id", table_name="processed_messages")
    op.drop_constraint("fk_processed_messages_user_id", "processed_messages", type_="foreignkey")
    op.drop_column("processed_messages", "user_id")
