from __future__ import annotations

from typing import Optional

from app.models import ApplicationPipeline, Job, UserJob
from app.services import application_pipeline_core as pipeline_core
from app.services.user_context import get_active_user_id
from app.services.vacancy_enrichment import enrich_job_from_url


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


def _enrich_fail_result(
    *,
    item_id: int,
    error: str,
    job_id: Optional[int] = None,
) -> dict:
    payload = {
        "ok": False,
        "status": "failed",
        "error": error,
        "item_id": item_id,
    }
    if job_id is not None:
        payload["job_id"] = job_id
    return payload


def enrich_pipeline_item_job(db, item_id: int) -> dict:
    item = _pipeline_item_by_id(db, item_id)
    if not item:
        return _enrich_fail_result(
            item_id=item_id,
            error="pipeline item not found",
        )
    if not pipeline_core.can_enrich_pipeline_status(item.status):
        return _enrich_fail_result(
            item_id=item_id,
            error="pipeline status is terminal",
            job_id=item.job_id,
        )
    job = db.query(Job).filter(Job.id == item.job_id).first()
    source = (job.source or "").strip().lower() if job else ""
    if pipeline_core.is_enrichment_disabled_for_source(source):
        return _enrich_fail_result(
            item_id=item_id,
            error=f"enrichment disabled for source: {source}",
            job_id=item.job_id,
        )
    result = enrich_job_from_url(
        db,
        item.job_id,
        is_auto=False,
        reset_auto_state=True,
    )
    if result.get("ok") and pipeline_core.promote_pipeline_item_to_enriched_if_needed(item):
        _commit_refresh_item(db, item)
    result["item_id"] = item_id
    return result


def enrich_pipeline_items(
    db,
    *,
    item_ids: list[int],
) -> dict[str, int]:
    summary = {
        "total": len(item_ids),
        "ok": 0,
        "failed": 0,
        "blocked": 0,
        "skipped": 0,
    }
    for item_id in item_ids:
        result = enrich_pipeline_item_job(db, int(item_id))
        status = str(result.get("status") or "").strip().lower()
        if status == "ok":
            summary["ok"] += 1
        elif status == "blocked":
            summary["blocked"] += 1
        elif status in {"failed", "too_short"}:
            summary["failed"] += 1
        else:
            summary["skipped"] += 1
    return summary
