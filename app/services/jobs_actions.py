from __future__ import annotations

import json

from app.models import (
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    Application,
    ApplicationPipeline,
    Job,
    JobAction,
)
from app.services.application_context import add_action_if_missing, is_deleted, remove_actions
from app.services.application_apply_adapters import prepare_apply_adapter_context
from app.services.application_pipeline import (
    clear_applied_artifacts,
    promote_pipeline_item_to_enriched_if_needed,
    set_pipeline_process_status_for_job,
)
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id
from app.services.vacancy_enrichment import enrich_job_from_url, save_manual_description_for_job
from app.services.user_jobs import is_job_assigned_to_active_user


def _job_exists(db, job_id: int) -> bool:
    return (
        db.query(Job.id).filter(Job.id == job_id).first() is not None
        and is_job_assigned_to_active_user(db, job_id=job_id)
    )


def load_visible_job_for_detail(db, job_id: int) -> Job | None:
    if not is_job_assigned_to_active_user(db, job_id=job_id):
        return None
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return None
    if (job.availability_status or "").strip().lower() == "unavailable":
        return None
    return job


def save_job_manual_description_action(
    db,
    *,
    job_id: int,
    manual_full_text: str,
) -> tuple[bool, bool, str | None]:
    if not _job_exists(db, job_id):
        return False, False, None
    user_id = get_active_user_id(db)
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return False, False, None

    changed, error = save_manual_description_for_job(job, manual_full_text)
    if error:
        return True, False, error

    if changed:
        pipeline_item = (
            db.query(ApplicationPipeline)
            .filter(
                ApplicationPipeline.job_id == job_id,
                ApplicationPipeline.user_id == user_id,
            )
            .order_by(ApplicationPipeline.id.desc())
            .first()
        )
        if pipeline_item:
            promote_pipeline_item_to_enriched_if_needed(pipeline_item)
        db.commit()

    return True, changed, None


def enrich_job_detail_action(db, *, job_id: int) -> bool:
    if not _job_exists(db, job_id):
        return False
    user_id = get_active_user_id(db)
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return False

    result = enrich_job_from_url(
        db,
        job_id,
        is_auto=False,
        reset_auto_state=True,
    )
    pipeline_item = (
        db.query(ApplicationPipeline)
        .filter(
            ApplicationPipeline.job_id == job_id,
            ApplicationPipeline.user_id == user_id,
        )
        .order_by(ApplicationPipeline.id.desc())
        .first()
    )
    if result.get("ok") and pipeline_item:
        if promote_pipeline_item_to_enriched_if_needed(pipeline_item):
            db.commit()
    return True


def set_job_pipeline_apply_in_progress_action(
    db,
    *,
    job_id: int,
) -> tuple[bool, bool, str | None]:
    item, changed, error = set_pipeline_process_status_for_job(
        db,
        job_id=job_id,
        target_status=PIPELINE_STATUS_APPLY_IN_PROGRESS,
    )
    if not item:
        return False, False, None
    adapter = prepare_apply_adapter_context(db, job_id=job_id)
    if adapter:
        add_action_if_missing(
            db,
            job_id=job_id,
            action_type="apply_adapter_prepared",
            payload_json=json.dumps(
                {
                    "adapter_id": adapter.adapter_id,
                    "mode": adapter.mode,
                    "manual_confirmation_required": adapter.manual_confirmation_required,
                    "can_auto_submit": adapter.can_auto_submit,
                    "next_url": adapter.next_url,
                    "proof_type": adapter.proof_type,
                },
                ensure_ascii=False,
            ),
        )
    return True, changed, error


def reactivate_job_action(db, *, job_id: int) -> bool:
    if not _job_exists(db, job_id):
        return False
    clear_applied_artifacts(db, job_id=job_id)
    db.commit()
    return True


def hide_job_action(db, *, job_id: int) -> bool:
    if not _job_exists(db, job_id):
        return False
    add_action_if_missing(db, job_id=job_id, action_type="hidden")
    return True


def unhide_job_action(db, *, job_id: int) -> bool:
    if not _job_exists(db, job_id):
        return False
    remove_actions(db, job_id=job_id, action_type="hidden")
    return True


def _job_has_applied_history(db, *, job_id: int) -> bool:
    user_id = get_active_user_id(db)
    if (
        db.query(Application.id)
        .filter(
            Application.job_id == job_id,
            Application.user_id == user_id,
        )
        .first()
        is not None
    ):
        return True
    if (
        db.query(ApplicationPipeline.id)
        .filter(
            ApplicationPipeline.job_id == job_id,
            ApplicationPipeline.user_id == user_id,
            ApplicationPipeline.status == PIPELINE_STATUS_APPLIED,
        )
        .first()
        is not None
    ):
        return True
    return (
        db.query(JobAction.id)
        .filter(
            JobAction.job_id == job_id,
            JobAction.user_id == user_id,
            JobAction.action_type == "applied",
        )
        .first()
        is not None
    )


def _remove_active_pipeline_row(db, *, job_id: int) -> int:
    user_id = get_active_user_id(db)
    return int(
        db.query(ApplicationPipeline)
        .filter(
            ApplicationPipeline.job_id == job_id,
            ApplicationPipeline.user_id == user_id,
        )
        .delete(synchronize_session=False)
    )


def delete_job_action(db, *, job_id: int) -> bool:
    if not _job_exists(db, job_id):
        return False
    if _job_has_applied_history(db, job_id=job_id):
        return False
    if is_deleted(db, job_id):
        _remove_active_pipeline_row(db, job_id=job_id)
        return True
    add_action_if_missing(
        db,
        job_id=job_id,
        action_type="deleted",
        action_at=utc_now_naive(),
    )
    _remove_active_pipeline_row(db, job_id=job_id)
    return True


def mark_job_unavailable_action(db, *, job_id: int) -> bool:
    if not _job_exists(db, job_id):
        return False
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return False
    now = utc_now_naive()
    job.availability_status = "unavailable"
    job.availability_checked_at = now
    job.availability_error = "manual_marked_unavailable"
    return True
