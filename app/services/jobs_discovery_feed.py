from __future__ import annotations

import json
from json import JSONDecodeError
from datetime import datetime
from math import ceil

from sqlalchemy.orm import load_only

from app.models import Job, JobAction, JobVariant, SourceRun, UserJob
from app.services.application_pipeline_core import requires_manual_description_before_pipeline
from app.services.company_application_history import company_application_history_by_job
from app.services.enrichment_state import is_job_effectively_enriched
from app.services.job_detail_view import job_public_url, split_city_tokens
from app.services.pagination import build_pagination_links
from app.services.job_scoring_sync import build_job_exclusion_blob
from app.services.scoring import exclusion_matches
from app.services.user_context import get_active_user_id


def sanitize_source_filters(
    available_sources: list[str],
    source_filters: list[str],
) -> list[str]:
    if not source_filters:
        return []
    allowed = set(available_sources)
    out: list[str] = []
    seen: set[str] = set()
    for raw in source_filters:
        source = str(raw or "").strip()
        if (not source) or (source not in allowed) or (source in seen):
            continue
        seen.add(source)
        out.append(source)
    return out


def resolve_jobs_sort(sort_by: str):
    current = str(sort_by or "").strip().lower()
    if current == "title":
        return (
            "title",
            [
                Job.title.asc().nullslast(),
                Job.company_name.asc().nullslast(),
                UserJob.score.desc(),
                Job.published_at.desc().nullslast(),
            ],
        )
    if current == "company":
        return (
            "company",
            [
                Job.company_name.asc().nullslast(),
                UserJob.score.desc(),
                Job.published_at.desc().nullslast(),
            ],
        )
    if current == "date":
        return (
            "date",
            [
                Job.published_at.desc().nullslast(),
                Job.last_seen_at.desc(),
                UserJob.score.desc(),
            ],
        )
    return (
        "score",
        [
            UserJob.score.desc(),
            Job.published_at.desc().nullslast(),
            Job.last_seen_at.desc(),
        ],
    )


def _variant_city_tokens(city: str | None, location_text: str | None) -> list[str]:
    city_text = (city or "").strip()
    if city_text:
        return [city_text]
    return split_city_tokens(location_text or "")


def _collect_page_related_cities(db, job_ids: list[int]) -> dict[int, list[str]]:
    if not job_ids:
        return {}

    rows = (
        db.query(JobVariant.job_id, JobVariant.city, JobVariant.location_text)
        .filter(JobVariant.job_id.in_(job_ids))
        .order_by(JobVariant.job_id.asc(), JobVariant.city.asc().nullslast(), JobVariant.last_seen_at.desc())
        .all()
    )
    by_job: dict[int, list[str]] = {}
    seen: dict[int, set[str]] = {}
    for job_id, city, location_text in rows:
        key_job_id = int(job_id)
        bucket = by_job.setdefault(key_job_id, [])
        seen_bucket = seen.setdefault(key_job_id, set())
        for token in _variant_city_tokens(city, location_text):
            key = token.lower()
            if key in seen_bucket:
                continue
            seen_bucket.add(key)
            bucket.append(token)
    return by_job


def _load_new_thresholds_by_source(db, jobs: list[Job]) -> dict[str, datetime]:
    sources = sorted(
        {str(job.source or "").strip() for job in jobs if str(job.source or "").strip()}
    )
    if not sources:
        return {}
    return {
        str(source): last_run_at
        for source, last_run_at in db.query(SourceRun.source, SourceRun.last_run_at)
        .filter(SourceRun.source.in_(sources))
        .all()
        if last_run_at is not None
    }


def _is_new_since_source_run(job: Job, thresholds_by_source: dict[str, datetime]) -> bool:
    source = str(job.source or "").strip()
    threshold = thresholds_by_source.get(source)
    first_seen_at = job.first_seen_at
    if threshold is None or first_seen_at is None:
        return False
    return first_seen_at >= threshold


def build_jobs_feed_page(
    db,
    *,
    q,
    inactive_cutoff,
    page: int,
    page_size: int,
    sort_by: str,
) -> dict[str, object]:
    normalized_sort, order_by = resolve_jobs_sort(sort_by)
    active_user_id = get_active_user_id(db)

    total_items = q.count()
    total_pages = max(1, ceil(total_items / page_size))
    safe_page = min(max(1, int(page or 1)), total_pages)
    start = (safe_page - 1) * page_size

    jobs = (
        q.options(
            load_only(
                Job.id,
                Job.title,
                Job.company_name,
                Job.company_city,
                Job.is_remote,
                Job.source,
                Job.score,
                Job.url,
                Job.external_id,
                Job.first_seen_at,
                Job.last_seen_at,
                Job.is_excluded,
                Job.location_text,
                Job.description_text,
                Job.availability_status,
                Job.enrichment_status,
                Job.vacancy_full_text,
            )
        )
        .order_by(*order_by)
        .offset(start)
        .limit(page_size)
        .all()
    )

    job_ids = [job.id for job in jobs]
    hidden_ids = set()
    cities_by_job = _collect_page_related_cities(db, job_ids)
    new_thresholds_by_source = _load_new_thresholds_by_source(db, jobs)
    pipeline_skipped_meta: dict[int, str] = {}
    user_job_meta: dict[int, tuple[float, int]] = {}
    if job_ids:
        user_job_meta = {
            int(job_id): (float(score or 0.0), int(is_excluded or 0))
            for job_id, score, is_excluded in db.query(
                UserJob.job_id,
                UserJob.score,
                UserJob.is_excluded,
            )
            .filter(
                UserJob.user_id == active_user_id,
                UserJob.job_id.in_(job_ids),
            )
            .all()
        }
        hidden_ids = {
            job_id
            for (job_id,) in db.query(JobAction.job_id)
            .filter(
                JobAction.job_id.in_(job_ids),
                JobAction.action_type == "hidden",
                JobAction.user_id == active_user_id,
            )
            .distinct()
            .all()
        }
        skipped_rows = (
            db.query(JobAction)
            .filter(
                JobAction.job_id.in_(job_ids),
                JobAction.action_type == "pipeline_skipped",
                JobAction.user_id == active_user_id,
            )
            .order_by(
                JobAction.job_id.asc(),
                JobAction.action_at.desc(),
                JobAction.id.desc(),
            )
            .all()
        )
        for row in skipped_rows:
            if row.job_id in pipeline_skipped_meta:
                continue
            reason = ""
            raw_payload = (row.payload_json or "").strip()
            if raw_payload:
                try:
                    payload = json.loads(raw_payload)
                    if isinstance(payload, dict):
                        reason = str(payload.get("reason") or "").strip()
                except JSONDecodeError:
                    reason = raw_payload[:200]
            pipeline_skipped_meta[row.job_id] = reason
    company_history_by_job = company_application_history_by_job(db, jobs, limit_per_job=3)

    items = []
    for job in jobs:
        company_history = company_history_by_job.get(int(job.id), [])
        is_unavailable = (job.availability_status or "").strip().lower() == "unavailable"
        is_inactive = bool(job.last_seen_at and job.last_seen_at < inactive_cutoff)
        skipped_reason = pipeline_skipped_meta.get(job.id, "")
        user_score, user_is_excluded = user_job_meta.get(
            int(job.id),
            (float(job.score or 0.0), int(job.is_excluded or 0)),
        )
        related_cities = cities_by_job.get(job.id) or []
        city_text = (
            "; ".join(related_cities)
            if len(related_cities) > 1
            else (related_cities[0] if related_cities else (job.company_city or ""))
        )
        exclude_reasons = (
            exclusion_matches(build_job_exclusion_blob(job))
            if int(user_is_excluded or 0)
            else []
        )
        items.append(
            {
                "id": job.id,
                "title": job.title,
                "company": job.company_name,
                "city": city_text,
                "is_remote": bool(job.is_remote),
                "source": job.source or "",
                "score": user_score,
                "url": job_public_url(job),
                "applied": False,
                "hidden": job.id in hidden_ids,
                "inactive": is_inactive,
                "unavailable": is_unavailable,
                "pipeline_skipped": job.id in pipeline_skipped_meta,
                "pipeline_skipped_reason": skipped_reason,
                "company_history": company_history,
                "company_history_count": len(company_history),
                "is_new": _is_new_since_source_run(job, new_thresholds_by_source),
                "exclude_reasons": exclude_reasons,
                "exclude_reasons_text": ", ".join(exclude_reasons),
                "enriched": is_job_effectively_enriched(job),
                "pipeline_add_blocked_manual_desc": requires_manual_description_before_pipeline(job),
            }
        )

    return {
        "items": items,
        "items_total": total_items,
        "page": safe_page,
        "total_pages": total_pages,
        "page_links": build_pagination_links(page=safe_page, total_pages=total_pages),
        "sort_by": normalized_sort,
    }
