from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Optional

from app.models import (
    Application,
    ApplicationDraft,
    ApplicationPipeline,
    Job,
    JobAction,
    PIPELINE_STATUSES_FLOW,
    PIPELINE_STATUSES_TERMINAL,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    PIPELINE_STATUS_DRAFT_READY,
    PIPELINE_STATUS_ENRICHED,
    PIPELINE_STATUS_NEW,
    PIPELINE_STATUS_REVIEWED,
    UserJob,
)
from app.services import application_pipeline_core as pipeline_core
from app.services import application_pipeline_enrichment as pipeline_enrichment
from app.services import application_pipeline_listing as pipeline_listing
from app.services.application_apply_metadata import (
    ApplyMetadata,
    apply_metadata_to_row,
    compact_apply_text,
    merge_apply_metadata,
    normalize_apply_channel,
)
from app.services.application_context import add_action_if_missing, remove_actions
from app.services.job_contacts import apply_contact_to_application_if_empty, get_user_job_contact
from app.services.normalize import make_fingerprint
from app.services.public_links import public_job_url
from app.services.time_utils import utc_now_naive
from app.services.url_security import safe_external_http_url
from app.services.user_context import get_active_user_id
from app.services.user_jobs import assign_job_to_active_user, is_job_assigned_to_active_user


PIPELINE_STATUS_LABELS = pipeline_core.PIPELINE_STATUS_LABELS
PIPELINE_ADD_ERROR_JOB_NOT_FOUND = "job_not_found"
PIPELINE_ADD_ERROR_MANUAL_DESCRIPTION_REQUIRED = "manual_description_required"


class PipelineAddError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_pipeline_status(value: Optional[str]) -> Optional[str]:
    return pipeline_core.normalize_pipeline_status(value)


def _form_text(form: Mapping[str, Any], name: str) -> str:
    value = form.get(name, "")
    return value if isinstance(value, str) else str(value or "")


def collect_manual_pipeline_job_form(form: Mapping[str, Any]) -> dict[str, str]:
    return {
        "company": _form_text(form, "company"),
        "title": _form_text(form, "title"),
        "city": _form_text(form, "city"),
        "url": _form_text(form, "url"),
    }


def collect_pipeline_remove_form(form: Mapping[str, Any]) -> dict[str, str]:
    return {"reason": _form_text(form, "reason")}


def collect_pipeline_enrich_filters(form: Mapping[str, Any]) -> dict[str, str | bool | Optional[str]]:
    status_filter = normalize_pipeline_status(_form_text(form, "status"))
    return {
        "status": status_filter,
        "include_applied": status_filter == PIPELINE_STATUS_APPLIED,
        "source": _form_text(form, "source").strip().lower(),
        "date_from_raw": _form_text(form, "date_from").strip(),
        "date_to_raw": _form_text(form, "date_to").strip(),
    }


def _safe_int(raw: object, default: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _pipeline_item_by_job_id(db, job_id: int) -> Optional[ApplicationPipeline]:
    user_id = get_active_user_id(db)
    return (
        db.query(ApplicationPipeline)
        .join(UserJob, UserJob.job_id == ApplicationPipeline.job_id)
        .filter(
            ApplicationPipeline.job_id == job_id,
            ApplicationPipeline.user_id == user_id,
            UserJob.user_id == user_id,
        )
        .order_by(ApplicationPipeline.id.desc())
        .first()
    )


def _pipeline_item_by_id(db, item_id: int) -> Optional[ApplicationPipeline]:
    user_id = get_active_user_id(db)
    return (
        db.query(ApplicationPipeline)
        .join(UserJob, UserJob.job_id == ApplicationPipeline.job_id)
        .filter(
            ApplicationPipeline.id == item_id,
            ApplicationPipeline.user_id == user_id,
            UserJob.user_id == user_id,
        )
        .order_by(ApplicationPipeline.id.desc())
        .first()
    )


def _commit_refresh_item(db, item: ApplicationPipeline) -> None:
    db.commit()
    db.refresh(item)


def _set_pipeline_status_clear_reason(item: ApplicationPipeline, status: str) -> None:
    item.status = status
    item.status_reason = None


def _is_enrichment_not_required_by_default(job: Job) -> bool:
    source = (job.source or "").strip().lower()
    if source != "arbeitnow":
        return False
    status = (job.enrichment_status or "").strip().lower()
    # If enrichment already produced an explicit result, don't override it.
    if status in ("ok", "failed", "blocked", "too_short"):
        return False
    if (job.enrichment_error or "").strip():
        return False
    return True


def can_enrich_pipeline_status(status: Optional[str]) -> bool:
    return pipeline_core.can_enrich_pipeline_status(status)


def is_enrichment_disabled_for_source(source: Optional[str]) -> bool:
    return pipeline_core.is_enrichment_disabled_for_source(source)


def requires_manual_description_before_pipeline(job: Job) -> bool:
    return pipeline_core.requires_manual_description_before_pipeline(job)


def promote_pipeline_item_to_enriched_if_needed(item: ApplicationPipeline) -> bool:
    return pipeline_core.promote_pipeline_item_to_enriched_if_needed(item)


def _set_or_create_pipeline_status_for_job(
    db,
    *,
    job_id: int,
    status: str,
    create_if_missing: bool = False,
    created_by: Optional[str] = None,
) -> Optional[ApplicationPipeline]:
    user_id = get_active_user_id(db)
    item = _pipeline_item_by_job_id(db, job_id)
    if item:
        _set_pipeline_status_clear_reason(item, status)
        return item
    if not create_if_missing:
        return None

    item = ApplicationPipeline(
        job_id=job_id,
        user_id=user_id,
        status=status,
        created_by=(created_by or "").strip() or None,
    )
    db.add(item)
    return item


def _pipeline_apply_metadata_source(db, *, job_id: int) -> Optional[ApplicationPipeline]:
    return _pipeline_item_by_job_id(db, job_id)


def _jobcenter_application_link(job: Job) -> str:
    return public_job_url(
        source=job.source,
        url=job.url,
        title=job.title,
        company=job.company_name,
        city=job.company_city or job.location_text,
    )


def save_apply_metadata_for_job(
    db,
    *,
    job_id: int,
    apply_channel: str = "",
    apply_channel_detail: str = "",
    user_note: str = "",
) -> tuple[bool, str | None]:
    job = db.query(Job).filter(Job.id == int(job_id)).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=int(job_id)):
        return False, "job_not_found"

    pipeline_item = _pipeline_item_by_job_id(db, int(job_id))
    if pipeline_item is None:
        return False, "pipeline_item_not_found"

    metadata = ApplyMetadata(
        normalize_apply_channel(apply_channel),
        compact_apply_text(apply_channel_detail),
        compact_apply_text(user_note, limit=1000),
    )
    apply_metadata_to_row(pipeline_item, metadata)

    user_id = get_active_user_id(db)
    app_row = (
        db.query(Application)
        .filter(
            Application.job_id == int(job_id),
            Application.user_id == int(user_id),
        )
        .order_by(Application.id.desc())
        .first()
    )
    if app_row is not None:
        apply_metadata_to_row(app_row, metadata)
    return True, None


def sync_applied_to_jobcenter(
    db,
    *,
    job_id: int,
    refresh_existing: bool = True,
    override_reason: str = "",
    gate_payload_json: str = "",
    apply_channel: str = "",
    apply_channel_detail: str = "",
    user_note: str = "",
) -> None:
    user_id = get_active_user_id(db)
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return
    if not is_job_assigned_to_active_user(db, job_id=job_id):
        return

    now = utc_now_naive()
    override_text = (override_reason or "").strip() or None
    gate_payload = (gate_payload_json or "").strip() or None
    pipeline_item = _pipeline_apply_metadata_source(db, job_id=job_id)
    apply_metadata = merge_apply_metadata(
        job=job,
        apply_channel=apply_channel,
        apply_channel_detail=apply_channel_detail,
        user_note=user_note,
        existing=pipeline_item,
    )
    if pipeline_item:
        apply_metadata_to_row(pipeline_item, apply_metadata)
    app_row = (
        db.query(Application)
        .filter(
            Application.job_id == job_id,
            Application.user_id == user_id,
        )
        .order_by(Application.id.desc())
        .first()
    )
    job_contact = get_user_job_contact(db, job_id=job_id)
    if not app_row:
        app_row = Application(
            job_id=job_id,
            user_id=user_id,
            bewerbungsdatum=now,
            unternehmen_name=job.company_name,
            unternehmen_city=job.company_city,
            stellenbeschreibung_title=job.title,
            art_der_bewerbung=4,
            quelle=job.source,
            link=_jobcenter_application_link(job),
            apply_override_reason=override_text,
            apply_gate_json=gate_payload,
        )
        apply_contact_to_application_if_empty(app_row, job_contact)
        apply_metadata_to_row(app_row, apply_metadata)
        db.add(app_row)
    elif refresh_existing:
        app_row.unternehmen_name = job.company_name
        app_row.unternehmen_city = job.company_city
        app_row.stellenbeschreibung_title = job.title
        app_row.quelle = job.source
        app_row.link = _jobcenter_application_link(job)
        if override_text:
            app_row.apply_override_reason = override_text
        if gate_payload:
            app_row.apply_gate_json = gate_payload
        apply_contact_to_application_if_empty(app_row, job_contact)
        apply_metadata_to_row(app_row, apply_metadata)
    else:
        apply_contact_to_application_if_empty(app_row, job_contact)
        apply_metadata_to_row(app_row, apply_metadata)

    add_action_if_missing(
        db,
        job_id=job_id,
        action_type="applied",
        action_at=now,
        payload_json=gate_payload,
    )


def mark_job_as_applied(
    db,
    *,
    job_id: int,
    create_pipeline_if_missing: bool = False,
    pipeline_created_by: Optional[str] = None,
    refresh_existing_application: bool = False,
    override_reason: str = "",
    gate_payload_json: str = "",
    apply_channel: str = "",
    apply_channel_detail: str = "",
    user_note: str = "",
) -> bool:
    user_id = get_active_user_id(db)
    job_exists = db.query(Job.id).filter(Job.id == job_id).first()
    if not job_exists:
        return False
    if not is_job_assigned_to_active_user(db, job_id=job_id):
        return False
    assign_job_to_active_user(db, job_id=job_id)

    sync_applied_to_jobcenter(
        db,
        job_id=job_id,
        refresh_existing=refresh_existing_application,
        override_reason=override_reason,
        gate_payload_json=gate_payload_json,
        apply_channel=apply_channel,
        apply_channel_detail=apply_channel_detail,
        user_note=user_note,
    )
    if (override_reason or "").strip():
        db.add(
            JobAction(
                job_id=job_id,
                user_id=user_id,
                action_type="apply_override",
                payload_json=json.dumps(
                    {"reason": (override_reason or "").strip()},
                    ensure_ascii=False,
                ),
            )
        )
    pipeline_item = _set_or_create_pipeline_status_for_job(
        db,
        job_id=job_id,
        status=PIPELINE_STATUS_APPLIED,
        create_if_missing=create_pipeline_if_missing,
        created_by=pipeline_created_by,
    )
    if pipeline_item:
        job = db.query(Job).filter(Job.id == job_id).first()
        apply_metadata_to_row(
            pipeline_item,
            merge_apply_metadata(
                job=job,
                apply_channel=apply_channel,
                apply_channel_detail=apply_channel_detail,
                user_note=user_note,
                existing=pipeline_item,
            ),
        )
    return True


def clear_applied_artifacts(
    db,
    *,
    job_id: int,
) -> None:
    user_id = get_active_user_id(db)
    remove_actions(db, job_id=job_id, action_type="applied")
    db.query(Application).filter(
        Application.job_id == job_id,
        Application.user_id == user_id,
    ).delete()


def _pipeline_rollback_status_after_unapply(db, *, job: Job) -> str:
    user_id = get_active_user_id(db)
    has_draft = (
        db.query(ApplicationDraft.id)
        .filter(
            ApplicationDraft.job_id == job.id,
            ApplicationDraft.user_id == user_id,
        )
        .first()
        is not None
    )
    if has_draft:
        return PIPELINE_STATUS_DRAFT_READY

    has_enrichment = bool((job.vacancy_full_text or "").strip()) or (
        (job.enrichment_status or "").strip().lower() in {"ok", "skipped_full_source"}
    )
    if has_enrichment:
        return PIPELINE_STATUS_ENRICHED
    return PIPELINE_STATUS_NEW


def mark_job_as_unapplied(
    db,
    *,
    job_id: int,
    create_pipeline_if_missing: bool = True,
    pipeline_created_by: Optional[str] = None,
) -> bool:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return False
    if not is_job_assigned_to_active_user(db, job_id=job_id):
        return False

    clear_applied_artifacts(db, job_id=job_id)
    rollback_status = _pipeline_rollback_status_after_unapply(db, job=job)

    _set_or_create_pipeline_status_for_job(
        db,
        job_id=job_id,
        status=rollback_status,
        create_if_missing=create_pipeline_if_missing,
        created_by=pipeline_created_by,
    )
    return True


def add_job_to_pipeline(
    db,
    job_id: int,
    *,
    created_by: Optional[str] = None,
    priority: int = 0,
) -> tuple[ApplicationPipeline, bool]:
    user_id = get_active_user_id(db)
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise ValueError("job not found")
    if not is_job_assigned_to_active_user(db, job_id=job_id):
        raise ValueError("job not found")
    if (job.availability_status or "").strip().lower() == "unavailable":
        raise ValueError("job not found")

    existing = _pipeline_item_by_job_id(db, job_id)
    if existing:
        return existing, False

    item = ApplicationPipeline(
        job_id=job_id,
        user_id=user_id,
        status=PIPELINE_STATUS_NEW,
        created_by=(created_by or "").strip() or None,
        priority=max(-100, min(100, _safe_int(priority, 0))),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item, True


def add_job_to_pipeline_checked(
    db,
    job_id: int,
    *,
    created_by: Optional[str] = None,
    priority: int = 0,
) -> tuple[ApplicationPipeline, bool]:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise PipelineAddError(PIPELINE_ADD_ERROR_JOB_NOT_FOUND)
    if not is_job_assigned_to_active_user(db, job_id=job_id):
        raise PipelineAddError(PIPELINE_ADD_ERROR_JOB_NOT_FOUND)
    if requires_manual_description_before_pipeline(job):
        raise PipelineAddError(PIPELINE_ADD_ERROR_MANUAL_DESCRIPTION_REQUIRED)
    try:
        return add_job_to_pipeline(
            db,
            job_id,
            created_by=created_by,
            priority=priority,
        )
    except ValueError as exc:
        raise PipelineAddError(PIPELINE_ADD_ERROR_JOB_NOT_FOUND) from exc


def create_manual_job_and_add_pipeline(
    db,
    *,
    company: str,
    title: str,
    city: str = "",
    url: str = "",
    created_by: Optional[str] = None,
    priority: int = 0,
) -> tuple[ApplicationPipeline, Job]:
    user_id = get_active_user_id(db)
    company = (company or "").strip() or "Unbekanntes Unternehmen"
    title = (title or "").strip() or "Unbenannte Stelle"
    city = (city or "").strip()
    url = safe_external_http_url(url)
    now = utc_now_naive()

    fingerprint = make_fingerprint(company, title)
    if db.query(Job.id).filter(Job.fingerprint == fingerprint).first():
        fingerprint = make_fingerprint(
            company,
            f"{title} {now.isoformat(timespec='seconds')}",
        )

    job = Job(
        source="user_added",
        external_id=None,
        fingerprint=fingerprint,
        title=title,
        company_name=company,
        company_city=city or None,
        company_site=None,
        location_text=city or None,
        country="DE",
        is_remote=0,
        distance_km=None,
        url=url or None,
        description_text=None,
        description_html=None,
        salary_text=None,
        source_meta_json=None,
        language_guess=None,
        seniority_guess=None,
        employment_type_guess=None,
        tags_json=None,
        score=0.0,
        published_at=None,
        first_seen_at=now,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )
    db.add(job)
    db.flush()
    assign_job_to_active_user(db, job_id=job.id)

    item = ApplicationPipeline(
        job_id=job.id,
        user_id=user_id,
        status=PIPELINE_STATUS_NEW,
        created_by=(created_by or "").strip() or "manual",
        priority=max(-100, min(100, _safe_int(priority, 0))),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    db.refresh(job)
    return item, job


def set_pipeline_process_status(
    db,
    item_id: int,
    *,
    target_status: str,
) -> tuple[Optional[ApplicationPipeline], bool, str]:
    item = _pipeline_item_by_id(db, item_id)
    if not item:
        return None, False, "pipeline item not found"

    target = normalize_pipeline_status(target_status)
    if target not in (
        PIPELINE_STATUS_DRAFT_READY,
        PIPELINE_STATUS_REVIEWED,
        PIPELINE_STATUS_APPLY_IN_PROGRESS,
    ):
        return item, False, "invalid process target"

    current = normalize_pipeline_status(item.status) or PIPELINE_STATUS_NEW
    if current in PIPELINE_STATUSES_TERMINAL or current == PIPELINE_STATUS_APPLIED:
        return item, False, "pipeline status is terminal"

    flow = list(PIPELINE_STATUSES_FLOW)
    idx_current = flow.index(current)
    idx_target = flow.index(target)
    if idx_current > idx_target:
        return item, False, "cannot move status backward"

    idx_draft_ready = flow.index(PIPELINE_STATUS_DRAFT_READY)
    idx_reviewed = flow.index(PIPELINE_STATUS_REVIEWED)
    if target == PIPELINE_STATUS_REVIEWED and idx_current < idx_draft_ready:
        return item, False, "draft is not ready"
    if target == PIPELINE_STATUS_APPLY_IN_PROGRESS and idx_current < idx_reviewed:
        return item, False, "review is not done"

    if current == target:
        return item, False, ""

    _set_pipeline_status_clear_reason(item, target)
    _commit_refresh_item(db, item)
    return item, True, ""


def set_pipeline_process_status_for_job(
    db,
    *,
    job_id: int,
    target_status: str,
) -> tuple[Optional[ApplicationPipeline], bool, str]:
    item = _pipeline_item_by_job_id(db, job_id)
    if not item:
        return None, False, "pipeline item not found"
    return set_pipeline_process_status(
        db,
        item.id,
        target_status=target_status,
    )


def return_pipeline_to_draft_ready_for_job(
    db,
    *,
    job_id: int,
) -> tuple[Optional[ApplicationPipeline], bool, str]:
    item = _pipeline_item_by_job_id(db, job_id)
    if not item:
        return None, False, "pipeline item not found"

    current = normalize_pipeline_status(item.status) or PIPELINE_STATUS_NEW
    if current != PIPELINE_STATUS_REVIEWED:
        return item, False, "only reviewed status can be returned to draft_ready"

    _set_pipeline_status_clear_reason(item, PIPELINE_STATUS_DRAFT_READY)
    _commit_refresh_item(db, item)
    return item, True, ""


def remove_pipeline_item(
    db,
    item_id: int,
    *,
    mark_skipped_for_jobs: bool = False,
    reason: str = "",
) -> bool:
    user_id = get_active_user_id(db)
    item = _pipeline_item_by_id(db, item_id)
    if not item:
        return False
    job_id = item.job_id
    db.delete(item)
    if mark_skipped_for_jobs and job_id:
        payload = {"reason": (reason or "").strip()}
        db.add(
            JobAction(
                job_id=job_id,
                user_id=user_id,
                action_type="pipeline_skipped",
                payload_json=json.dumps(payload, ensure_ascii=False),
            )
        )
    db.commit()
    return True


def enrich_pipeline_item_job(
    db,
    item_id: int,
) -> dict:
    return pipeline_enrichment.enrich_pipeline_item_job(db, item_id)


def list_pipeline_item_ids(
    db,
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    source: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> list[int]:
    return pipeline_listing.list_pipeline_item_ids(
        db,
        status=status,
        include_applied=include_applied,
        source=source,
        date_from=date_from,
        date_to=date_to,
    )


def enrich_pipeline_items(
    db,
    *,
    item_ids: list[int],
) -> dict[str, int]:
    return pipeline_enrichment.enrich_pipeline_items(
        db,
        item_ids=item_ids,
    )


def list_pipeline_sources(db, *, include_applied: bool = True) -> list[str]:
    return pipeline_listing.list_pipeline_sources(db, include_applied=include_applied)


def count_pipeline_items(
    db,
    *,
    status: Optional[str] = None,
    include_applied: bool = True,
    source: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> int:
    return pipeline_listing.count_pipeline_items(
        db,
        status=status,
        include_applied=include_applied,
        source=source,
        date_from=date_from,
        date_to=date_to,
    )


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
    return pipeline_listing.list_pipeline_items(
        db,
        status=status,
        include_applied=include_applied,
        source=source,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
