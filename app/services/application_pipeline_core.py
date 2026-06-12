from __future__ import annotations

from typing import Optional

from app.models import (
    ApplicationPipeline,
    Job,
    PIPELINE_STATUSES_ALL,
    PIPELINE_STATUSES_FLOW,
    PIPELINE_STATUSES_TERMINAL,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_ENRICHED,
    PIPELINE_STATUS_FAILED,
    PIPELINE_STATUS_NEW,
    PIPELINE_STATUS_SKIPPED,
)
from app.i18n import T
from app.services.enrichment_state import is_job_effectively_enriched


PIPELINE_STATUS_LABELS = {
    "new": T["pipeline.status.new"],
    "enriched": T["pipeline.status.enriched"],
    "draft_ready": T["pipeline.status.draft_ready"],
    "reviewed": T["pipeline.status.reviewed"],
    "apply_in_progress": T["pipeline.status.apply_in_progress"],
    "applied": T["pipeline.status.applied"],
    "failed": T["pipeline.status.failed"],
    "skipped": T["pipeline.status.skipped"],
}

ENRICHMENT_DISABLED_SOURCES = {"jooble", "indeed_email"}


def normalize_pipeline_status(value: Optional[str]) -> Optional[str]:
    status = str(value or "").strip().lower()
    if status == "shortlisted":
        status = PIPELINE_STATUS_NEW
    if not status:
        return None
    if status in PIPELINE_STATUSES_ALL:
        return status
    return None


def can_enrich_pipeline_status(status: Optional[str]) -> bool:
    normalized = normalize_pipeline_status(status)
    if not normalized:
        return False
    return normalized not in (
        PIPELINE_STATUS_APPLIED,
        PIPELINE_STATUS_FAILED,
        PIPELINE_STATUS_SKIPPED,
    )


def is_enrichment_disabled_for_source(source: Optional[str]) -> bool:
    value = (source or "").strip().lower()
    if not value:
        return False
    return value in ENRICHMENT_DISABLED_SOURCES


def requires_manual_description_before_pipeline(job: Job) -> bool:
    source = (job.source or "").strip().lower()
    if source not in ENRICHMENT_DISABLED_SOURCES:
        return False
    return not is_job_effectively_enriched(job)


def promote_pipeline_item_to_enriched_if_needed(item: ApplicationPipeline) -> bool:
    current = normalize_pipeline_status(item.status) or PIPELINE_STATUS_NEW
    if current in PIPELINE_STATUSES_TERMINAL or current == PIPELINE_STATUS_APPLIED:
        return False

    flow = list(PIPELINE_STATUSES_FLOW)
    try:
        idx_cur = flow.index(current)
    except ValueError:
        idx_cur = 0
    idx_target = flow.index(PIPELINE_STATUS_ENRICHED)
    if idx_cur >= idx_target:
        return False

    item.status = PIPELINE_STATUS_ENRICHED
    item.status_reason = None
    return True
