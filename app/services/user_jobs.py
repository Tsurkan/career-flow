from __future__ import annotations

from app.models import Job, User, UserJob
from app.services.job_scoring_sync import sync_user_job_score_fields
from app.services.ingest_runtime_context import get_current_ingest_user_id
from app.services.user_context import get_active_user_id


def assign_job_to_user(db, *, user_id: int | None, job_id: int) -> bool:
    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        uid = 0
    try:
        jid = int(job_id or 0)
    except (TypeError, ValueError):
        jid = 0
    if uid <= 0 or jid <= 0:
        return False
    if db.query(User.id).filter(User.id == uid).first() is None:
        return False
    job = db.query(Job).filter(Job.id == jid).first()
    if not job:
        return False

    exists = (
        db.query(UserJob)
        .filter(
            UserJob.user_id == uid,
            UserJob.job_id == jid,
        )
        .first()
    )
    if exists:
        sync_user_job_score_fields(exists, job)
        return False
    for pending in list(getattr(db, "new", ())):
        if not isinstance(pending, UserJob):
            continue
        if int(getattr(pending, "user_id", 0) or 0) != uid:
            continue
        if int(getattr(pending, "job_id", 0) or 0) != jid:
            continue
        return False

    user_job = UserJob(user_id=uid, job_id=jid)
    sync_user_job_score_fields(user_job, job)
    db.add(user_job)
    return True


def assign_job_to_active_user(db, *, job_id: int) -> bool:
    return assign_job_to_user(db, user_id=get_active_user_id(db), job_id=job_id)


def assign_job_to_ingest_user(db, *, job_id: int) -> bool:
    ingest_user_id = get_current_ingest_user_id()
    if ingest_user_id is None:
        ingest_user_id = get_active_user_id(db)
    return assign_job_to_user(db, user_id=ingest_user_id, job_id=job_id)


def is_job_assigned_to_active_user(db, *, job_id: int) -> bool:
    user_id = get_active_user_id(db)
    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        return False
    jid = int(job_id)
    for pending in list(getattr(db, "new", ())):
        if not isinstance(pending, UserJob):
            continue
        if int(getattr(pending, "user_id", 0) or 0) != uid:
            continue
        if int(getattr(pending, "job_id", 0) or 0) != jid:
            continue
        return True
    return (
        db.query(UserJob.id)
        .filter(
            UserJob.user_id == uid,
            UserJob.job_id == jid,
        )
        .first()
        is not None
    )
