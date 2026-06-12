from __future__ import annotations

from app.services.jobs_actions import (
    delete_job_action,
    enrich_job_detail_action,
    hide_job_action,
    load_visible_job_for_detail,
    mark_job_unavailable_action,
    reactivate_job_action,
    save_job_manual_description_action,
    set_job_pipeline_apply_in_progress_action,
    unhide_job_action,
)
from app.services.application_pipeline import save_apply_metadata_for_job
from app.services.jobs_discovery_feed import build_jobs_feed_page
from app.services.jobs_listing_context import build_jobs_listing_context
from app.services.jobs_query_telemetry import log_jobs_query_telemetry
from app.services.jobs_runtime_views import (
    build_job_detail_page_context,
    build_jobs_smart_alerts_payload,
)
from app.services.jobs_workspace_views import (
    build_processed_page_payload,
    build_waiting_page_payload,
)

__all__ = [
    "build_job_detail_page_context",
    "build_jobs_feed_page",
    "build_jobs_listing_context",
    "build_jobs_smart_alerts_payload",
    "build_processed_page_payload",
    "build_waiting_page_payload",
    "delete_job_action",
    "enrich_job_detail_action",
    "hide_job_action",
    "load_visible_job_for_detail",
    "log_jobs_query_telemetry",
    "mark_job_unavailable_action",
    "reactivate_job_action",
    "save_apply_metadata_for_job",
    "save_job_manual_description_action",
    "set_job_pipeline_apply_in_progress_action",
    "unhide_job_action",
]
