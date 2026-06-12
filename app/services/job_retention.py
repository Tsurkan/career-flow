from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.config import settings
from app.db import SessionLocal
from app.models import (
    Application,
    ApplicationDraft,
    ApplicationPipeline,
    Job,
    JobAction,
    JobContact,
    JobcenterReportItem,
    JobSource,
    JobTombstone,
    JobVariant,
    Proof,
    UserJob,
)
from app.services.time_utils import utc_now_naive


LOGGER = logging.getLogger(__name__)

_LAST_CLEANUP_AT: datetime | None = None
_CLEANUP_LOCK = threading.Lock()


def _cleanup_cutoff(days: int) -> datetime:
    return utc_now_naive() - timedelta(days=max(0, int(days or 0)))


def _protected_job_ids_selects() -> list:
    return [
        select(Application.job_id),
        select(Application.job_id).join(
            JobcenterReportItem,
            JobcenterReportItem.application_id == Application.id,
        ),
        select(JobAction.job_id).where(JobAction.action_type == "applied"),
        select(ApplicationPipeline.job_id),
        select(ApplicationDraft.job_id),
        select(Proof.job_id),
    ]


def _apply_unprotected_filter(query):
    for protected_select in _protected_job_ids_selects():
        query = query.filter(~Job.id.in_(protected_select))
    return query


def _add_deleted_job_tombstone(db, job: Job, *, reason: str) -> None:
    fingerprint = (job.fingerprint or "").strip()
    source = (job.source or "").strip()
    if not fingerprint or not source:
        return

    existing = db.query(JobTombstone).filter(JobTombstone.fingerprint == fingerprint).first()
    if existing is None and job.external_id:
        existing = (
            db.query(JobTombstone)
            .filter(
                JobTombstone.source == source,
                JobTombstone.external_id == job.external_id,
            )
            .first()
        )

    if existing is None:
        db.add(
            JobTombstone(
                old_job_id=job.id,
                source=source,
                external_id=job.external_id,
                fingerprint=fingerprint,
                title=job.title or "",
                company_name=job.company_name or "",
                url=job.url,
                reason=reason,
                deleted_at=utc_now_naive(),
            )
        )
        return

    existing.old_job_id = existing.old_job_id or job.id
    existing.source = existing.source or source
    existing.external_id = existing.external_id or job.external_id
    existing.title = existing.title or (job.title or "")
    existing.company_name = existing.company_name or (job.company_name or "")
    existing.url = existing.url or job.url
    existing.reason = existing.reason or reason


def _action_cutoff_for_reason(reason: str) -> datetime | None:
    if reason == "deleted":
        return _cleanup_cutoff(settings.job_cleanup_deleted_days)
    if reason == "hidden":
        return _cleanup_cutoff(settings.job_cleanup_hidden_days)
    return None


def _cleanup_user_assignments_for_action(db, *, job_id: int, reason: str) -> int:
    cutoff = _action_cutoff_for_reason(reason)
    if cutoff is None:
        return 0
    action_user_ids = [
        int(user_id)
        for (user_id,) in (
            db.query(JobAction.user_id)
            .filter(
                JobAction.job_id == job_id,
                JobAction.action_type == reason,
                JobAction.action_at <= cutoff,
                JobAction.user_id.isnot(None),
            )
            .distinct()
            .all()
        )
        if user_id is not None
    ]
    if not action_user_ids:
        return 0
    return int(
        db.query(UserJob)
        .filter(
            UserJob.job_id == job_id,
            UserJob.user_id.in_(action_user_ids),
        )
        .delete(synchronize_session=False)
    )


def _select_cleanup_candidates(db, *, limit: int) -> list[tuple[int, str]]:
    selected: list[tuple[int, str]] = []
    seen: set[int] = set()

    def add_rows(rows, reason: str) -> None:
        for (job_id,) in rows:
            if job_id in seen:
                continue
            seen.add(job_id)
            selected.append((int(job_id), reason))
            if len(selected) >= limit:
                return

    deleted_cutoff = _cleanup_cutoff(settings.job_cleanup_deleted_days)
    hidden_cutoff = _cleanup_cutoff(settings.job_cleanup_hidden_days)
    unavailable_cutoff = _cleanup_cutoff(settings.job_cleanup_unavailable_days)
    inactive_cutoff = _cleanup_cutoff(settings.job_cleanup_inactive_days)

    deleted_query = (
        db.query(Job.id)
        .join(JobAction, JobAction.job_id == Job.id)
        .filter(JobAction.action_type == "deleted", JobAction.action_at <= deleted_cutoff)
        .distinct()
        .order_by(Job.id.asc())
    )
    deleted_query = _apply_unprotected_filter(deleted_query)
    add_rows(deleted_query.limit(limit).all(), "deleted")

    if len(selected) < limit:
        hidden_query = (
            db.query(Job.id)
            .join(JobAction, JobAction.job_id == Job.id)
            .filter(JobAction.action_type == "hidden", JobAction.action_at <= hidden_cutoff)
            .distinct()
            .order_by(Job.id.asc())
        )
        hidden_query = _apply_unprotected_filter(hidden_query)
        add_rows(hidden_query.limit(limit - len(selected)).all(), "hidden")

    if len(selected) < limit:
        unavailable_query = (
            db.query(Job.id)
            .filter(
                Job.availability_status == "unavailable",
                func.coalesce(Job.availability_checked_at, Job.last_seen_at, Job.first_seen_at)
                <= unavailable_cutoff,
            )
            .order_by(Job.id.asc())
        )
        unavailable_query = _apply_unprotected_filter(unavailable_query)
        add_rows(unavailable_query.limit(limit - len(selected)).all(), "unavailable")

    if len(selected) < limit:
        inactive_query = (
            db.query(Job.id)
            .filter(
                Job.last_seen_at.isnot(None),
                Job.last_seen_at <= inactive_cutoff,
            )
            .order_by(Job.last_seen_at.asc(), Job.id.asc())
        )
        inactive_query = _apply_unprotected_filter(inactive_query)
        add_rows(inactive_query.limit(limit - len(selected)).all(), "inactive")

    return selected


def cleanup_unused_jobs(*, limit: int | None = None) -> dict[str, int]:
    if not settings.job_cleanup_enabled:
        return {"deleted": 0, "tombstoned": 0, "protected_skipped": 0}

    batch_limit = max(1, int(limit or settings.job_cleanup_batch_size or 500))
    db = SessionLocal()
    try:
        candidates = _select_cleanup_candidates(db, limit=batch_limit)
        if not candidates:
            return {"deleted": 0, "tombstoned": 0, "protected_skipped": 0}

        by_id = {job_id: reason for job_id, reason in candidates}
        job_ids = list(by_id.keys())
        jobs = db.query(Job).filter(Job.id.in_(job_ids)).all()
        jobs_by_id = {job.id: job for job in jobs}
        delete_ids: list[int] = []
        tombstoned = 0
        protected_skipped = 0
        for job_id, reason in by_id.items():
            job = jobs_by_id.get(job_id)
            if job is None:
                continue
            if reason in {"deleted", "hidden"}:
                _cleanup_user_assignments_for_action(db, job_id=job_id, reason=reason)
            remaining_user_jobs = (
                db.query(UserJob.id)
                .filter(UserJob.job_id == job_id)
                .first()
                is not None
            )
            if remaining_user_jobs:
                protected_skipped += 1
                continue
            if reason == "deleted" or (
                reason == "unavailable"
                and (job.availability_error or "") == "manual_marked_unavailable"
            ):
                _add_deleted_job_tombstone(db, job, reason=reason)
                tombstoned += 1
            delete_ids.append(job_id)

        if not delete_ids:
            if protected_skipped:
                db.commit()
                return {"deleted": 0, "tombstoned": 0, "protected_skipped": protected_skipped}
            return {"deleted": 0, "tombstoned": 0, "protected_skipped": 0}

        for model in (UserJob, JobSource, JobVariant, JobContact, JobAction):
            db.query(model).filter(model.job_id.in_(delete_ids)).delete(synchronize_session=False)
        db.query(Job).filter(Job.id.in_(delete_ids)).delete(synchronize_session=False)
        db.commit()

        result = {
            "deleted": len(delete_ids),
            "tombstoned": tombstoned,
            "protected_skipped": protected_skipped,
        }
        LOGGER.info(
            "job_retention_cleanup deleted=%s tombstoned=%s",
            result["deleted"],
            result["tombstoned"],
        )
        return result
    except Exception:
        db.rollback()
        LOGGER.exception("job_retention_cleanup_failed")
        return {"deleted": 0, "tombstoned": 0, "protected_skipped": 0}
    finally:
        db.close()


def run_job_retention_cleanup_if_due(*, force: bool = False) -> dict[str, int] | None:
    global _LAST_CLEANUP_AT

    if not settings.job_cleanup_enabled:
        return None

    now = utc_now_naive()
    interval = timedelta(hours=max(1, int(settings.job_cleanup_interval_hours or 24)))
    with _CLEANUP_LOCK:
        if not force and _LAST_CLEANUP_AT is not None and (now - _LAST_CLEANUP_AT) < interval:
            return None
        _LAST_CLEANUP_AT = now

    return cleanup_unused_jobs()
