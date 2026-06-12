from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.i18n import T
from app.models import Application, Job
from app.services.company_identity import normalize_company_key
from app.services.company_profiles import company_profile_keys_for_name
from app.services.time_utils import format_date_de
from app.services.user_context import get_active_user_id


def normalize_company_history_key(value: str | None) -> str:
    return normalize_company_key(value)


def _application_keys(app_row: Application, job: Job) -> set[str]:
    keys = {
        normalize_company_history_key(getattr(app_row, "unternehmen_name", "")),
        normalize_company_history_key(getattr(job, "company_name", "")),
    }
    keys.discard("")
    return keys


def _history_row(app_row: Application, job: Job) -> dict[str, Any]:
    status = str(getattr(app_row, "ergebnis", "") or "").strip()
    return {
        "application_id": int(app_row.id),
        "job_id": int(job.id),
        "title": str(getattr(app_row, "stellenbeschreibung_title", "") or getattr(job, "title", "") or ""),
        "company": str(getattr(app_row, "unternehmen_name", "") or getattr(job, "company_name", "") or ""),
        "city": str(getattr(app_row, "unternehmen_city", "") or getattr(job, "company_city", "") or ""),
        "applied_at": app_row.bewerbungsdatum,
        "applied_at_label": format_date_de(app_row.bewerbungsdatum),
        "status_label": status or T.get("pipeline.status.applied", "Applied"),
    }


def list_company_application_history(
    db,
    *,
    company_name: str | None,
    exclude_job_id: int | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    keys = company_profile_keys_for_name(db, company_name=company_name)
    if not keys:
        return []
    user_id = get_active_user_id(db)
    rows = (
        db.query(Application, Job)
        .join(Job, Application.job_id == Job.id)
        .filter(Application.user_id == user_id)
        .order_by(Application.bewerbungsdatum.desc(), Application.id.desc())
        .all()
    )

    out: list[dict[str, Any]] = []
    seen_application_ids: set[int] = set()
    for app_row, job in rows:
        if exclude_job_id is not None and int(job.id) == int(exclude_job_id):
            continue
        if not (keys & _application_keys(app_row, job)):
            continue
        app_id = int(app_row.id)
        if app_id in seen_application_ids:
            continue
        seen_application_ids.add(app_id)
        out.append(_history_row(app_row, job))
        if len(out) >= max(1, int(limit)):
            break
    return out


def company_application_history_by_job(
    db,
    jobs: Iterable[Job],
    *,
    limit_per_job: int = 5,
) -> dict[int, list[dict[str, Any]]]:
    jobs_list = [job for job in jobs if getattr(job, "id", None)]
    if not jobs_list:
        return {}
    user_id = get_active_user_id(db)
    rows = (
        db.query(Application, Job)
        .join(Job, Application.job_id == Job.id)
        .filter(Application.user_id == user_id)
        .order_by(Application.bewerbungsdatum.desc(), Application.id.desc())
        .all()
    )

    out: dict[int, list[dict[str, Any]]] = {}
    for target in jobs_list:
        target_keys = company_profile_keys_for_name(
            db,
            company_name=getattr(target, "company_name", ""),
            user_id=user_id,
        )
        history: list[dict[str, Any]] = []
        seen_application_ids: set[int] = set()
        if target_keys:
            for app_row, job in rows:
                if int(job.id) == int(target.id):
                    continue
                if not (target_keys & _application_keys(app_row, job)):
                    continue
                app_id = int(app_row.id)
                if app_id in seen_application_ids:
                    continue
                seen_application_ids.add(app_id)
                history.append(_history_row(app_row, job))
                if len(history) >= max(1, int(limit_per_job)):
                    break
        out[int(target.id)] = history
    return out
