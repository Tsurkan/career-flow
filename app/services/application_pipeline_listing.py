from __future__ import annotations

from datetime import datetime, timedelta
from functools import cmp_to_key
from typing import Optional

from sqlalchemy import asc, desc

from app.models import (
    ApplicationDraft,
    ApplicationPipeline,
    Job,
    JobAction,
    JobSource,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    PIPELINE_STATUS_DRAFT_READY,
    PIPELINE_STATUS_ENRICHED,
    PIPELINE_STATUS_NEW,
    PIPELINE_STATUS_REVIEWED,
    UserJob,
)
from app.services.application_pipeline_core import (
    PIPELINE_STATUS_LABELS,
    can_enrich_pipeline_status,
    is_enrichment_disabled_for_source,
    normalize_pipeline_status,
    requires_manual_description_before_pipeline,
)
from app.services.company_application_history import company_application_history_by_job
from app.services.public_links import ba_jobdetail_url, public_job_url
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id
from app.i18n import T


PIPELINE_SLA_DRAFT_READY_HOURS = 48
PIPELINE_SLA_REVIEWED_HOURS = 24
PIPELINE_SLA_APPLY_IN_PROGRESS_HOURS = 24


def _t(key: str) -> str:
    return T.get(key, key)


def pipeline_sla_payload(*, status: str, updated_at: datetime | None, now: datetime | None = None) -> dict:
    normalized = normalize_pipeline_status(status) or PIPELINE_STATUS_NEW
    thresholds = {
        PIPELINE_STATUS_DRAFT_READY: (
            PIPELINE_SLA_DRAFT_READY_HOURS,
            "pipeline.sla.draft_ready",
        ),
        PIPELINE_STATUS_REVIEWED: (
            PIPELINE_SLA_REVIEWED_HOURS,
            "pipeline.sla.reviewed",
        ),
        PIPELINE_STATUS_APPLY_IN_PROGRESS: (
            PIPELINE_SLA_APPLY_IN_PROGRESS_HOURS,
            "pipeline.sla.apply_in_progress",
        ),
    }
    threshold = thresholds.get(normalized)
    if not threshold or not isinstance(updated_at, datetime):
        return {"state": "", "age_hours": 0, "label": "", "requires_action": False}
    threshold_hours, label_key = threshold
    current = now or utc_now_naive()
    age_hours = max(0, int((current - updated_at).total_seconds() // 3600))
    if age_hours < threshold_hours:
        return {"state": "", "age_hours": age_hours, "label": "", "requires_action": False}
    return {
        "state": "warn",
        "age_hours": age_hours,
        "label": _t(label_key).format(hours=age_hours),
        "requires_action": True,
    }


def _load_effective_pipeline_rows(
    db,
    *,
    source: Optional[str] = None,
) -> tuple[Optional[int], list[tuple[ApplicationPipeline, Job]]]:
    user_id = get_active_user_id(db)
    q = (
        db.query(ApplicationPipeline, Job)
        .join(Job, Job.id == ApplicationPipeline.job_id)
        .join(UserJob, UserJob.job_id == ApplicationPipeline.job_id)
        .filter(ApplicationPipeline.user_id == user_id)
        .filter(UserJob.user_id == user_id)
        .filter((Job.availability_status.is_(None)) | (Job.availability_status != "unavailable"))
        .filter(
            ~ApplicationPipeline.job_id.in_(
                db.query(JobAction.job_id).filter(
                    JobAction.user_id == user_id,
                    JobAction.action_type == "deleted",
                )
            )
        )
    )
    source_value = (source or "").strip().lower()
    if source_value:
        q = q.filter(Job.source == source_value)
    best_by_job_id: dict[int, tuple[ApplicationPipeline, Job]] = {}
    for row in q.all():
        item, job = row
        job_id = int(getattr(job, "id", 0) or 0)
        if not job_id:
            continue
        current = best_by_job_id.get(job_id)
        if current is None or _compare_desc_updated_then_id(row, current) < 0:
            best_by_job_id[job_id] = row
    return user_id, list(best_by_job_id.values())


def _filter_effective_pipeline_rows(
    rows: list[tuple[ApplicationPipeline, Job]],
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> list[tuple[ApplicationPipeline, Job]]:
    normalized_status = normalize_pipeline_status(status)
    date_to_exclusive = (date_to + timedelta(days=1)) if isinstance(date_to, datetime) else None
    out: list[tuple[ApplicationPipeline, Job]] = []
    for item, job in rows:
        effective_status = normalize_pipeline_status(item.status) or PIPELINE_STATUS_NEW
        if normalized_status:
            if effective_status != normalized_status:
                continue
        elif not include_applied and effective_status == PIPELINE_STATUS_APPLIED:
            continue
        created_at = item.created_at
        if isinstance(date_from, datetime) and (created_at is None or created_at < date_from):
            continue
        if isinstance(date_to_exclusive, datetime) and (created_at is None or created_at >= date_to_exclusive):
            continue
        out.append((item, job))
    return out


def _compare_desc_updated_then_id(
    left: tuple[ApplicationPipeline, Job],
    right: tuple[ApplicationPipeline, Job],
) -> int:
    left_item, _left_job = left
    right_item, _right_job = right
    left_updated = left_item.updated_at or datetime.min
    right_updated = right_item.updated_at or datetime.min
    if left_updated != right_updated:
        return -1 if left_updated > right_updated else 1
    left_id = int(left_item.id or 0)
    right_id = int(right_item.id or 0)
    if left_id != right_id:
        return -1 if left_id > right_id else 1
    return 0


def _normalize_sort_value(value: object) -> object:
    if isinstance(value, str):
        return value.lower()
    return value


def _compare_pipeline_rows(
    left: tuple[ApplicationPipeline, Job],
    right: tuple[ApplicationPipeline, Job],
    *,
    primary_getter,
    direction: str,
) -> int:
    left_value = _normalize_sort_value(primary_getter(left))
    right_value = _normalize_sort_value(primary_getter(right))
    if left_value is None and right_value is not None:
        primary_cmp = 1
    elif left_value is not None and right_value is None:
        primary_cmp = -1
    elif left_value is None and right_value is None:
        primary_cmp = 0
    else:
        if left_value < right_value:
            primary_cmp = -1
        elif left_value > right_value:
            primary_cmp = 1
        else:
            primary_cmp = 0
    if direction == "desc":
        primary_cmp *= -1
    if primary_cmp != 0:
        return primary_cmp
    return _compare_desc_updated_then_id(left, right)


def _effective_job_url(job: Job) -> str:
    raw = public_job_url(
        source=job.source,
        url=job.url,
        title=job.title,
        company=job.company_name,
        city=job.company_city,
    )
    if raw:
        return raw
    if (job.source or "").strip().lower() == "ba":
        return ba_jobdetail_url(job.external_id)
    return ""


def _build_jobsource_urls(db, job_ids: list[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    if not job_ids:
        return out
    rows = (
        db.query(
            JobSource.job_id,
            JobSource.source,
            JobSource.external_id,
            JobSource.url,
        )
        .filter(JobSource.job_id.in_(job_ids))
        .order_by(
            asc(JobSource.job_id),
            desc(JobSource.last_seen_at),
            desc(JobSource.id),
        )
        .all()
    )
    for job_id, source, external_id, url in rows:
        if job_id in out:
            continue
        raw = public_job_url(source=source, url=url)
        if raw:
            out[job_id] = raw
            continue
        if (source or "").strip().lower() == "ba":
            ba_url = ba_jobdetail_url(external_id)
            if ba_url:
                out[job_id] = ba_url
    return out


def _is_enrichment_not_required_by_default(job: Job) -> bool:
    source = (job.source or "").strip().lower()
    if source != "arbeitnow":
        return False
    status = (job.enrichment_status or "").strip().lower()
    if status in ("ok", "failed", "blocked", "too_short"):
        return False
    if (job.enrichment_error or "").strip():
        return False
    return True


def _pipeline_items_query(
    db,
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    source: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
):
    _user_id, rows = _load_effective_pipeline_rows(
        db,
        source=source,
    )
    return _filter_effective_pipeline_rows(
        rows,
        status=status,
        include_applied=include_applied,
        date_from=date_from,
        date_to=date_to,
    )


def _load_user_job_scores(db, *, user_id: int | None, job_ids: list[int]) -> dict[int, float]:
    if not user_id or not job_ids:
        return {}
    return {
        int(job_id): float(score or 0.0)
        for job_id, score in db.query(UserJob.job_id, UserJob.score)
        .filter(
            UserJob.user_id == user_id,
            UserJob.job_id.in_(job_ids),
        )
        .all()
    }


def list_pipeline_item_ids(
    db,
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    source: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> list[int]:
    rows = _pipeline_items_query(
        db,
        status=status,
        include_applied=include_applied,
        source=source,
        date_from=date_from,
        date_to=date_to,
    )
    rows = sorted(rows, key=cmp_to_key(_compare_desc_updated_then_id))
    return [int(item.id) for item, _job in rows if getattr(item, "id", None)]


def list_pipeline_sources(db, *, include_applied: bool = True) -> list[str]:
    _user_id, rows = _load_effective_pipeline_rows(db)
    if not include_applied:
        rows = [
            (item, job)
            for item, job in rows
            if (normalize_pipeline_status(item.status) or PIPELINE_STATUS_NEW) != PIPELINE_STATUS_APPLIED
        ]
    sources = sorted({str(job.source).strip() for _item, job in rows if str(job.source or "").strip()})
    return sources


def count_pipeline_items(
    db,
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    source: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> int:
    return int(len(
        _pipeline_items_query(
            db,
            status=status,
            include_applied=include_applied,
            source=source,
            date_from=date_from,
            date_to=date_to,
        )
    ))


def list_pipeline_items(
    db,
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    source: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    sort_by: str = "updated_at",
    sort_dir: str = "desc",
    page: Optional[int] = None,
    page_size: Optional[int] = None,
) -> list[dict]:
    user_id, rows = _load_effective_pipeline_rows(
        db,
        source=source,
    )
    rows = _filter_effective_pipeline_rows(
        rows,
        status=status,
        include_applied=include_applied,
        date_from=date_from,
        date_to=date_to,
    )
    job_ids_all = [int(job.id) for _item, job in rows if getattr(job, "id", None)]
    score_by_job_id = _load_user_job_scores(
        db,
        user_id=user_id,
        job_ids=job_ids_all,
    )

    sort_key = (sort_by or "").strip().lower()
    direction = (sort_dir or "").strip().lower()
    if direction not in ("asc", "desc"):
        direction = "desc"

    sort_columns = {
        "status": lambda row: row[0].status,
        "title": lambda row: row[1].title,
        "company": lambda row: row[1].company_name,
        "source": lambda row: row[1].source,
        "score": lambda row: score_by_job_id.get(int(row[1].id), float(row[1].score or 0.0)),
        "enrichment": lambda row: row[1].enrichment_status,
        "created_at": lambda row: row[0].created_at,
        "updated_at": lambda row: row[0].updated_at,
    }
    primary_getter = sort_columns.get(sort_key, lambda row: row[0].updated_at)
    rows = sorted(
        rows,
        key=cmp_to_key(
            lambda left, right: _compare_pipeline_rows(
                left,
                right,
                primary_getter=primary_getter,
                direction=direction,
            )
        ),
    )

    if page_size is not None:
        size = max(1, int(page_size))
        num = max(1, int(page or 1))
        start = (num - 1) * size
        rows = rows[start:start + size]

    job_ids = [job.id for _, job in rows if getattr(job, "id", None)]

    draft_job_ids = {
        int(job_id)
        for (job_id,) in db.query(ApplicationDraft.job_id)
        .filter(
            ApplicationDraft.job_id.in_(job_ids),
            ApplicationDraft.user_id == user_id,
        )
        .all()
    } if job_ids else set()
    jobsource_urls = _build_jobsource_urls(
        db,
        job_ids,
    )
    company_history_by_job = company_application_history_by_job(db, [job for _, job in rows])

    items: list[dict] = []
    for item, job in rows:
        company_history = company_history_by_job.get(int(job.id), [])
        effective_url = _effective_job_url(job) or jobsource_urls.get(job.id, "")
        enrichment_not_required = _is_enrichment_not_required_by_default(job)
        source_enrich_disabled = is_enrichment_disabled_for_source(job.source)
        has_draft = job.id in draft_job_ids
        normalized_status = normalize_pipeline_status(item.status) or PIPELINE_STATUS_NEW
        manual_description_needed = requires_manual_description_before_pipeline(job)
        enrichment_failed = bool(job.enrichment_error) or (job.enrichment_status or "") in {
            "failed",
            "blocked",
            "too_short",
        }
        enrichment_done = enrichment_not_required or bool((job.vacancy_full_text or "").strip()) or bool(job.enriched_at) or (job.enrichment_status or "") in {
            "ok",
            "skipped_full_source",
        }
        pdf_ready = has_draft and normalized_status in {
            PIPELINE_STATUS_REVIEWED,
            PIPELINE_STATUS_APPLY_IN_PROGRESS,
            PIPELINE_STATUS_APPLIED,
        }
        sla = pipeline_sla_payload(status=normalized_status, updated_at=item.updated_at)
        if manual_description_needed:
            next_step_label = _t("pipeline.next_step.add_description")
        elif normalized_status in {PIPELINE_STATUS_NEW, PIPELINE_STATUS_ENRICHED} and not has_draft:
            next_step_label = _t("pipeline.next_step.create_draft")
        elif has_draft and normalized_status in {
            PIPELINE_STATUS_NEW,
            PIPELINE_STATUS_ENRICHED,
            PIPELINE_STATUS_DRAFT_READY,
        }:
            next_step_label = _t("pipeline.next_step.review_draft")
        elif normalized_status == PIPELINE_STATUS_REVIEWED:
            next_step_label = _t("pipeline.next_step.start_apply")
        elif normalized_status == PIPELINE_STATUS_APPLY_IN_PROGRESS:
            next_step_label = _t("pipeline.next_step.confirm_sent")
        elif normalized_status == PIPELINE_STATUS_APPLIED:
            next_step_label = _t("pipeline.next_step.wait_response")
        else:
            next_step_label = ""
        open_draft_by_default = has_draft and normalized_status in {
            PIPELINE_STATUS_NEW,
            PIPELINE_STATUS_ENRICHED,
            PIPELINE_STATUS_DRAFT_READY,
        }
        primary_href = (
            f"/applications/drafts/{job.id}"
            if open_draft_by_default
            else f"/jobs/{job.id}"
        )
        primary_title = (
            _t("pipeline.primary.open_draft")
            if open_draft_by_default
            else _t("pipeline.primary.open_job")
        )
        items.append(
            {
                "id": item.id,
                "job_id": item.job_id,
                "status": normalized_status,
                "status_label": PIPELINE_STATUS_LABELS.get(normalized_status, normalized_status),
                "status_reason": item.status_reason or "",
                "created_by": item.created_by or "",
                "apply_channel": item.apply_channel or "",
                "apply_channel_detail": item.apply_channel_detail or "",
                "user_note": item.user_note or "",
                "created_at": item.created_at,
                "updated_at": item.updated_at,
                "job": {
                    "id": job.id,
                    "title": job.title,
                    "company_name": job.company_name,
                    "company_city": job.company_city or "",
                    "source": job.source or "",
                    "url": effective_url,
                    "score": score_by_job_id.get(int(job.id), float(job.score or 0.0)),
                    "vacancy_full_text": job.vacancy_full_text or "",
                    "enrichment_status": job.enrichment_status or "",
                    "enrichment_error": job.enrichment_error or "",
                    "enriched_at": job.enriched_at,
                },
                "enrichment_not_required": enrichment_not_required,
                "enrich_disabled_source": source_enrich_disabled,
                "has_draft": has_draft,
                "manual_description_needed": manual_description_needed,
                "enrichment_failed": enrichment_failed,
                "enrichment_done": enrichment_done,
                "pdf_ready": pdf_ready,
                "sla": sla,
                "company_history": company_history,
                "company_history_count": len(company_history),
                "next_step_label": next_step_label,
                "primary_href": primary_href,
                "primary_title": primary_title,
                "can_enrich": bool(effective_url)
                and can_enrich_pipeline_status(normalized_status)
                and not source_enrich_disabled,
            }
        )
    return items
