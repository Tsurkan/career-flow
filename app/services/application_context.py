from __future__ import annotations

from datetime import datetime, timedelta

from app.config import settings
from app.models import Application, Job, JobAction, JobContact, UserJob
from app.services.application_status import is_report_candidate
from app.services.job_contacts import apply_contact_to_application_if_empty
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id
from app.services.user_jobs import is_job_assigned_to_active_user


def _load_effective_applications(db) -> tuple[int | None, list[Application]]:
    user_id = get_active_user_id(db)
    rows = (
        db.query(Application)
        .filter(Application.user_id == user_id)
        .order_by(Application.bewerbungsdatum.desc(), Application.id.desc())
        .all()
    )
    return user_id, rows


def apply_job_contact_fallbacks_to_applications(
    db,
    *,
    user_id: int | None,
    apps: list[Application],
) -> None:
    if user_id is None or not apps:
        return
    job_ids = {int(app.job_id) for app in apps if getattr(app, "job_id", None)}
    if not job_ids:
        return
    contacts = (
        db.query(JobContact)
        .filter(JobContact.user_id == int(user_id), JobContact.job_id.in_(job_ids))
        .order_by(JobContact.updated_at.desc(), JobContact.id.desc())
        .all()
    )
    contacts_by_job_id: dict[int, JobContact] = {}
    for contact in contacts:
        contacts_by_job_id.setdefault(int(contact.job_id), contact)
    for app in apps:
        apply_contact_to_application_if_empty(app, contacts_by_job_id.get(int(app.job_id)))


def has_action(db, job_id: int, action_type: str) -> bool:
    user_id = get_active_user_id(db)
    return (
        db.query(JobAction.id)
        .filter(
            JobAction.job_id == job_id,
            JobAction.action_type == action_type,
            JobAction.user_id == user_id,
        )
        .first()
        is not None
    )


def _job_exists(db, job_id: int) -> bool:
    return (
        db.query(Job.id).filter(Job.id == job_id).first() is not None
        and is_job_assigned_to_active_user(db, job_id=job_id)
    )


def add_action_if_missing(
    db,
    *,
    job_id: int,
    action_type: str,
    action_at: datetime | None = None,
    payload_json: str | None = None,
) -> bool:
    user_id = get_active_user_id(db)
    if not _job_exists(db, job_id):
        return False

    for pending in list(getattr(db, "new", ())):
        if not isinstance(pending, JobAction):
            continue
        if int(getattr(pending, "job_id", 0) or 0) != int(job_id):
            continue
        if str(getattr(pending, "action_type", "") or "") != action_type:
            continue
        if int(getattr(pending, "user_id", 0) or 0) != int(user_id or 0):
            continue
        return False

    if has_action(db, job_id, action_type):
        return False
    db.add(
        JobAction(
            job_id=job_id,
            user_id=user_id,
            action_type=action_type,
            action_at=action_at or utc_now_naive(),
            payload_json=payload_json,
        )
    )
    return True


def remove_actions(
    db,
    *,
    job_id: int,
    action_type: str,
) -> int:
    user_id = get_active_user_id(db)
    return int(
        db.query(JobAction)
        .filter(
            JobAction.job_id == job_id,
            JobAction.action_type == action_type,
            JobAction.user_id == user_id,
        )
        .delete()
    )


def deleted_cutoff() -> datetime:
    return utc_now_naive() - timedelta(days=settings.deleted_hide_days)


def is_deleted(db, job_id: int) -> bool:
    user_id = get_active_user_id(db)
    return (
        db.query(JobAction.id)
        .filter(
            JobAction.job_id == job_id,
            JobAction.action_type == "deleted",
            JobAction.user_id == user_id,
        )
        .first()
        is not None
    )


def is_deleted_recent(db, job_id: int) -> bool:
    cutoff = deleted_cutoff()
    user_id = get_active_user_id(db)
    return (
        db.query(JobAction.id)
        .filter(
            JobAction.job_id == job_id,
            JobAction.action_type == "deleted",
            JobAction.action_at >= cutoff,
            JobAction.user_id == user_id,
        )
        .first()
        is not None
    )


def get_deleted_job_ids(db) -> set[int]:
    user_id = get_active_user_id(db)
    rows = (
        db.query(JobAction.job_id)
        .filter(
            JobAction.action_type == "deleted",
            JobAction.user_id == user_id,
        )
        .distinct()
        .all()
    )
    return {jid for (jid,) in rows}


def load_jobs_by_ids(db, job_ids: set[int]) -> dict[int, Job]:
    if not job_ids:
        return {}
    rows = db.query(Job).filter(Job.id.in_(job_ids)).all()
    return {row.id: row for row in rows}


def ensure_applications_for_applied(db) -> int:
    user_id = get_active_user_id(db)
    applied = (
        db.query(JobAction)
        .filter(
            JobAction.action_type == "applied",
            JobAction.user_id == user_id,
        )
        .all()
    )
    if not applied:
        return 0

    job_ids = {a.job_id for a in applied}
    existing_ids = {
        jid
        for (jid,) in db.query(Application.job_id).filter(Application.user_id == user_id).all()
    }

    earliest_by_job = {}
    for a in applied:
        cur = earliest_by_job.get(a.job_id)
        if not cur or (a.action_at and a.action_at < cur):
            earliest_by_job[a.job_id] = a.action_at

    missing_ids = [jid for jid in job_ids if jid not in existing_ids]
    if not missing_ids:
        return 0

    jobs = (
        db.query(Job)
        .join(UserJob, UserJob.job_id == Job.id)
        .filter(
            Job.id.in_(missing_ids),
            UserJob.user_id == user_id,
        )
        .all()
    )
    contacts = (
        db.query(JobContact)
        .filter(JobContact.user_id == int(user_id), JobContact.job_id.in_(missing_ids))
        .order_by(JobContact.updated_at.desc(), JobContact.id.desc())
        .all()
    )
    contacts_by_job_id: dict[int, JobContact] = {}
    for contact in contacts:
        contacts_by_job_id.setdefault(int(contact.job_id), contact)
    created = 0
    for job in jobs:
        app_row = Application(
            job_id=job.id,
            user_id=user_id,
            bewerbungsdatum=earliest_by_job.get(job.id) or utc_now_naive(),
            unternehmen_name=job.company_name,
            unternehmen_city=job.company_city,
            stellenbeschreibung_title=job.title,
            art_der_bewerbung=4,
            quelle=job.source,
            link=job.url,
        )
        apply_contact_to_application_if_empty(app_row, contacts_by_job_id.get(int(job.id)))
        db.add(app_row)
        created += 1

    db.commit()
    return created


def get_report_candidates(db) -> list[Application]:
    user_id, apps = _load_effective_applications(db)
    apply_job_contact_fallbacks_to_applications(db, user_id=user_id, apps=apps)
    now = utc_now_naive()
    return [
        a
        for a in apps
        if is_report_candidate(
            a.bewerbungsdatum,
            a.ergebnis,
            a.jobcenter_last_reported_at,
            a.jobcenter_last_reported_ergebnis,
            now,
        )
    ]


def load_applications_jobs_context(
    db,
) -> tuple[list[Application], datetime, set[int], dict[int, Job]]:
    _user_id, apps = _load_effective_applications(db)
    now = utc_now_naive()
    deleted_ids: set[int] = set()
    jobs_by_id = load_jobs_by_ids(db, {a.job_id for a in apps})
    return apps, now, deleted_ids, jobs_by_id
