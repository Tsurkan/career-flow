"""initial schema and postgres indexes

Revision ID: 20260417_000001
Revises:
Create Date: 2026-04-17 22:05:00
"""

from __future__ import annotations

from alembic import op

from app import models  # noqa: F401
from app.db import Base
from app.db_schema_indexes import POSTGRES_INDEX_SQL


# revision identifiers, used by Alembic.
revision = "20260417_000001"
down_revision = None
branch_labels = None
depends_on = None


def _postgres_index_sql() -> tuple[str, ...]:
    return POSTGRES_INDEX_SQL


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    if bind.dialect.name != "postgresql":
        return
    for sql in _postgres_index_sql():
        op.execute(sql)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for index_name in (
        "idx_jobs_company_name_trgm",
        "idx_jobs_title_trgm",
        "idx_candidate_unclear_status",
        "idx_candidate_projects_profile",
        "idx_candidate_skills_profile",
        "idx_candidate_documents_profile_type",
        "idx_application_drafts_updated_at",
        "idx_application_drafts_job_id",
        "idx_application_pipeline_priority",
        "idx_application_pipeline_updated_at",
        "idx_application_pipeline_created_at",
        "idx_application_pipeline_status",
        "idx_processed_messages_processed_at",
        "idx_processed_messages_provider",
        "idx_job_variants_city",
        "idx_job_variants_job_source",
        "idx_source_run_history_source_finished",
        "idx_source_run_history_ok_finished",
        "idx_job_actions_hidden_job_partial",
        "idx_job_actions_deleted_job_partial",
        "idx_job_actions_applied_job_partial",
        "idx_job_actions_action_time",
        "idx_job_actions_action_job",
        "idx_job_actions_job_action",
        "idx_jobs_listing_fast",
        "idx_jobs_availability_status",
        "idx_jobs_is_excluded",
        "idx_jobs_enriched_at",
        "idx_jobs_company_name",
        "idx_jobs_score",
        "idx_jobs_is_remote",
        "idx_jobs_source",
        "idx_jobs_first_seen_at",
        "idx_jobs_published_at",
        "idx_jobs_last_seen_at",
    ):
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
