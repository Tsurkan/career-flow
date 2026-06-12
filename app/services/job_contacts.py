from __future__ import annotations

import re

from app.models import Application, Job, JobContact
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id
from app.services.user_jobs import is_job_assigned_to_active_user


def compact_contact_text(value: str | None, *, limit: int = 255) -> str:
    clean = " ".join(str(value or "").strip().split())
    return clean[:limit] if limit > 0 else clean


def normalize_email(value: str | None) -> str:
    clean = compact_contact_text(value, limit=255).lower()
    if not clean:
        return ""
    match = re.search(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w.-]+\.[A-Za-z]{2,}", clean)
    return match.group(0) if match else clean


def get_user_job_contact(db, *, job_id: int) -> JobContact | None:
    user_id = get_active_user_id(db)
    return (
        db.query(JobContact)
        .filter(JobContact.job_id == int(job_id), JobContact.user_id == int(user_id))
        .order_by(JobContact.updated_at.desc(), JobContact.id.desc())
        .first()
    )


def job_contact_payload(row: JobContact | None) -> dict[str, str]:
    return {
        "name": str(getattr(row, "name", "") or ""),
        "email": str(getattr(row, "email", "") or ""),
        "phone": str(getattr(row, "phone", "") or ""),
        "source": str(getattr(row, "source", "") or ""),
    }


def contact_kontakt_text(row: JobContact | None) -> str:
    bits = [
        str(getattr(row, "email", "") or "").strip(),
        str(getattr(row, "phone", "") or "").strip(),
    ]
    return " / ".join(bit for bit in bits if bit)


def apply_contact_to_application_if_empty(app_row: Application, contact: JobContact | None) -> None:
    if contact is None:
        return
    contact_name = str(getattr(contact, "name", "") or "").strip()
    contact_kontakt = contact_kontakt_text(contact)
    if contact_name and not (app_row.ansprechpartner_name or "").strip():
        app_row.ansprechpartner_name = contact_name
    if contact_kontakt and not (app_row.ansprechpartner_kontakt or "").strip():
        app_row.ansprechpartner_kontakt = contact_kontakt


def save_user_job_contact(
    db,
    *,
    job_id: int,
    name: str = "",
    email: str = "",
    phone: str = "",
    source: str = "user_entered",
) -> tuple[JobContact | None, str | None]:
    job = db.query(Job).filter(Job.id == int(job_id)).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=int(job_id)):
        return None, "job_not_found"

    user_id = get_active_user_id(db)
    row = get_user_job_contact(db, job_id=int(job_id))
    if row is None:
        row = JobContact(job_id=int(job_id), user_id=int(user_id))
        db.add(row)

    row.name = compact_contact_text(name, limit=255) or None
    row.email = normalize_email(email) or None
    row.phone = compact_contact_text(phone, limit=64) or None
    row.source = compact_contact_text(source, limit=32) or "user_entered"
    row.updated_at = utc_now_naive()
    app_row = (
        db.query(Application)
        .filter(Application.job_id == int(job_id), Application.user_id == int(user_id))
        .order_by(Application.id.desc())
        .first()
    )
    if app_row is not None:
        apply_contact_to_application_if_empty(app_row, row)
    return row, None
