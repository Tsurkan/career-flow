from __future__ import annotations

from typing import Mapping

from app.models import Job


def _clean(value: object, *, max_len: int | None = None) -> str:
    text = str(value or "").strip()
    if max_len is not None:
        return text[:max_len].strip()
    return text


def update_job_from_form(db, *, job_id: int, form_payload: Mapping[str, object]) -> tuple[bool, str | None]:
    job = db.get(Job, job_id)
    if job is None:
        return False, "job_not_found"

    title = _clean(form_payload.get("title"), max_len=255)
    company_name = _clean(form_payload.get("company_name"), max_len=255)
    if not title or not company_name:
        return True, "required"

    job.title = title
    job.company_name = company_name
    job.company_city = _clean(form_payload.get("company_city"), max_len=128) or None
    job.url = _clean(form_payload.get("url")) or None
    job.is_remote = 1 if str(form_payload.get("is_remote") or "").strip() == "1" else 0

    return True, None
