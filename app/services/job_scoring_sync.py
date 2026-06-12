from __future__ import annotations

from app.models import Job, UserJob
from app.services.scoring import is_excluded, score_job
from app.services.user_context import get_active_user_id


def build_job_score_blob(job: Job) -> str:
    return (
        f"{job.title}\n{job.company_name}\n{job.location_text or ''}\n"
        f"{job.vacancy_full_text or job.description_text or ''}"
    )


def build_job_exclusion_blob(job: Job) -> str:
    return str(job.title or "")


def evaluate_job_score_fields(job: Job) -> tuple[float, int]:
    return (
        float(score_job(build_job_score_blob(job)) or 0.0),
        1 if is_excluded(build_job_exclusion_blob(job)) else 0,
    )


def sync_job_score_fields(
    job: Job,
    *,
    update_score: bool = True,
    update_excluded: bool = True,
) -> bool:
    changed = False

    if update_score:
        new_score = float(score_job(build_job_score_blob(job)) or 0.0)
    else:
        new_score = float(job.score or 0.0)
    if update_excluded:
        excluded = 1 if is_excluded(build_job_exclusion_blob(job)) else 0
    else:
        excluded = int(job.is_excluded or 0)

    if update_score and float(job.score or 0.0) != new_score:
        job.score = new_score
        changed = True
    if update_excluded and int(job.is_excluded or 0) != excluded:
        job.is_excluded = excluded
        changed = True

    return changed


def sync_user_job_score_fields(
    user_job: UserJob,
    job: Job,
    *,
    update_score: bool = True,
    update_excluded: bool = True,
) -> bool:
    changed = False
    new_score = (
        float(score_job(build_job_score_blob(job)) or 0.0)
        if update_score
        else float(user_job.score or 0.0)
    )
    if update_excluded:
        excluded = 1 if is_excluded(build_job_exclusion_blob(job)) else 0
    else:
        excluded = int(user_job.is_excluded or 0)

    if update_score and float(user_job.score or 0.0) != new_score:
        user_job.score = new_score
        changed = True
    if update_excluded and int(user_job.is_excluded or 0) != excluded:
        user_job.is_excluded = excluded
        changed = True
    return changed


def sync_user_job_score_for_job(
    db,
    *,
    job_id: int,
    user_id: int | None,
    update_score: bool = True,
    update_excluded: bool = True,
) -> bool:
    try:
        uid = int(user_id or 0)
        jid = int(job_id or 0)
    except (TypeError, ValueError):
        return False
    if uid <= 0 or jid <= 0:
        return False
    row = (
        db.query(UserJob, Job)
        .join(Job, Job.id == UserJob.job_id)
        .filter(UserJob.user_id == uid, UserJob.job_id == jid)
        .first()
    )
    if not row:
        return False
    user_job, job = row
    return sync_user_job_score_fields(
        user_job,
        job,
        update_score=update_score,
        update_excluded=update_excluded,
    )


def rescore_all_jobs(
    db,
    *,
    update_score: bool = True,
    update_excluded: bool = True,
) -> tuple[int, int]:
    user_id = get_active_user_id(db)
    rows_q = db.query(UserJob, Job).join(Job, Job.id == UserJob.job_id).filter(UserJob.user_id == user_id)
    total = int(rows_q.count())
    updated = 0
    for user_job, job in rows_q.yield_per(200):
        if sync_user_job_score_fields(
            user_job,
            job,
            update_score=update_score,
            update_excluded=update_excluded,
        ):
            updated += 1
    db.commit()
    return updated, total
