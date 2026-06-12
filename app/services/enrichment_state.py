from __future__ import annotations

from typing import Optional


_ENRICHMENT_POSITIVE_STATUSES = {"ok", "skipped_full_source"}
_FULL_BY_DEFAULT_SOURCES = {"arbeitnow"}


def is_enrichment_status_positive(status: Optional[str]) -> bool:
    return (status or "").strip().lower() in _ENRICHMENT_POSITIVE_STATUSES


def is_source_full_by_default(source: Optional[str]) -> bool:
    return (source or "").strip().lower() in _FULL_BY_DEFAULT_SOURCES


def is_effectively_enriched(
    *,
    source: Optional[str],
    enrichment_status: Optional[str],
    vacancy_full_text: Optional[str],
) -> bool:
    if (vacancy_full_text or "").strip():
        return True
    if is_enrichment_status_positive(enrichment_status):
        return True
    if is_source_full_by_default(source):
        return True
    return False


def is_job_effectively_enriched(job) -> bool:
    return is_effectively_enriched(
        source=getattr(job, "source", None),
        enrichment_status=getattr(job, "enrichment_status", None),
        vacancy_full_text=getattr(job, "vacancy_full_text", None),
    )
