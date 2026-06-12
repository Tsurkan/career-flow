from __future__ import annotations

from app.models import Application, Job
from app.services.application_status import is_no_response, is_report_candidate, normalize_ergebnis
from app.services.application_context import apply_job_contact_fallbacks_to_applications
from app.services.public_links import public_job_url
from app.services.time_utils import format_date_de, format_date_iso, utc_now_naive
from app.services.url_security import safe_external_http_url
from app.services.user_context import get_active_user_id
from app.i18n import T


def _t(key: str) -> str:
    return T.get(key, key)


def _load_effective_application_rows(
    db,
    *,
    user_id: int | None = None,
) -> tuple[int | None, list[tuple[Application, Job]]]:
    active_user_id = user_id if user_id is not None else get_active_user_id(db)
    rows = (
        db.query(Application, Job)
        .join(Job, Job.id == Application.job_id)
        .filter(Application.user_id == active_user_id)
        .filter(Application.bewerbungsdatum.is_not(None))
        .filter((Job.availability_status.is_(None)) | (Job.availability_status != "unavailable"))
        .order_by(Application.bewerbungsdatum.desc(), Application.id.desc())
        .all()
    )
    return active_user_id, rows


def _application_item_base(app_row: Application, job: Job) -> dict[str, object]:
    return {
        "app_id": app_row.id,
        "job_id": job.id,
        "title": job.title,
        "company": app_row.unternehmen_name or job.company_name,
        "city": app_row.unternehmen_city or job.company_city or "",
        "bewerbungsdatum": format_date_de(app_row.bewerbungsdatum),
        "ergebnis": app_row.ergebnis or "",
    }


def _application_public_link(app_row: Application, job: Job) -> str:
    app_link = safe_external_http_url(app_row.link)
    if app_link:
        return app_link
    return public_job_url(
        source=job.source,
        url=job.url,
        title=job.title,
        company=job.company_name,
        city=job.company_city or job.location_text,
    )


def _processed_status_key(ergebnis: str, no_response: bool) -> str:
    norm = normalize_ergebnis(ergebnis)
    if no_response:
        return "no_response"
    if norm in {"offer", "rejected"}:
        return norm
    if norm in {"reply", "interview"} or not norm:
        return ""
    return "other"


def _waiting_status_key(ergebnis: str, no_response: bool) -> str:
    if no_response:
        return ""
    norm = normalize_ergebnis(ergebnis)
    if not norm:
        return "waiting"
    if norm in {"reply", "interview"}:
        return norm
    return ""


def _waiting_status_payload(*, status_key: str, age_days: int) -> dict[str, str]:
    if status_key == "reply":
        return {
            "active_status_class": "",
            "active_status_label": _t("jobs.waiting.status.reply"),
            "follow_up_state": "ok",
            "follow_up_label": _t("jobs.waiting.next.check_reply"),
            "next_step": _t("jobs.waiting.next_step.reply"),
        }
    if status_key == "interview":
        return {
            "active_status_class": "info",
            "active_status_label": _t("jobs.waiting.status.interview"),
            "follow_up_state": "warn",
            "follow_up_label": _t("jobs.waiting.next.prepare"),
            "next_step": _t("jobs.waiting.next_step.interview"),
        }
    if age_days <= 3:
        return {
            "active_status_class": "",
            "active_status_label": _t("jobs.waiting.status.waiting"),
            "follow_up_state": "ok",
            "follow_up_label": _t("jobs.waiting.next.fresh"),
            "next_step": _t("jobs.waiting.next_step.fresh"),
        }
    if age_days < 7:
        return {
            "active_status_class": "",
            "active_status_label": _t("jobs.waiting.status.waiting"),
            "follow_up_state": "warn",
            "follow_up_label": _t("jobs.waiting.next.check_inbox"),
            "next_step": _t("jobs.waiting.next_step.check_inbox"),
        }
    if age_days < 14:
        return {
            "active_status_class": "",
            "active_status_label": _t("jobs.waiting.status.waiting"),
            "follow_up_state": "warn",
            "follow_up_label": _t("jobs.waiting.next.follow_up"),
            "next_step": _t("jobs.waiting.next_step.follow_up"),
        }
    return {
        "active_status_class": "",
        "active_status_label": _t("jobs.waiting.status.waiting"),
        "follow_up_state": "danger",
        "follow_up_label": _t("jobs.waiting.next.follow_up_again"),
        "next_step": _t("jobs.waiting.next_step.follow_up_again"),
    }


def list_waiting_items(db, *, user_id: int | None = None) -> list[dict[str, object]]:
    now = utc_now_naive()
    _active_user_id, rows = _load_effective_application_rows(db, user_id=user_id)
    items: list[dict[str, object]] = []
    for app_row, job in rows:
        no_response = is_no_response(app_row.bewerbungsdatum, app_row.ergebnis, now)
        status_key = _waiting_status_key(app_row.ergebnis or "", no_response)
        if not status_key:
            continue
        item = _application_item_base(app_row, job)
        applied_at = getattr(app_row, "bewerbungsdatum", None)
        age_days = max(0, (now.date() - applied_at.date()).days) if applied_at else 0
        waiting_payload = _waiting_status_payload(status_key=status_key, age_days=age_days)
        item["age_days"] = age_days
        item["status_key"] = status_key
        item["active_status_class"] = waiting_payload["active_status_class"]
        item["active_status_label"] = waiting_payload["active_status_label"]
        item["follow_up_state"] = waiting_payload["follow_up_state"]
        item["follow_up_label"] = waiting_payload["follow_up_label"]
        item["next_step"] = waiting_payload["next_step"]
        item["_sort_ts"] = int(applied_at.timestamp()) if applied_at else 0
        item["link"] = _application_public_link(app_row, job)
        items.append(item)
    return items


def list_processed_items(
    db,
    *,
    allowed_statuses: set[str],
    user_id: int | None = None,
) -> list[dict[str, object]]:
    now = utc_now_naive()
    _active_user_id, rows = _load_effective_application_rows(db, user_id=user_id)
    items: list[dict[str, object]] = []
    for app_row, job in rows:
        no_response = is_no_response(app_row.bewerbungsdatum, app_row.ergebnis, now)
        status_key = _processed_status_key(app_row.ergebnis or "", no_response)
        if not status_key or status_key not in allowed_statuses:
            continue
        item = _application_item_base(app_row, job)
        item["no_response"] = no_response
        item["status_key"] = status_key
        applied_at = getattr(app_row, "bewerbungsdatum", None)
        item["age_days"] = max(0, (now.date() - applied_at.date()).days) if applied_at else 0
        item["_sort_ts"] = int(app_row.bewerbungsdatum.timestamp()) if app_row.bewerbungsdatum else 0
        items.append(item)
    return items


def load_jobcenter_page_data(
    db,
    *,
    user_id: int | None = None,
) -> dict[str, object]:
    now = utc_now_naive()
    active_user_id, rows = _load_effective_application_rows(db, user_id=user_id)
    apply_job_contact_fallbacks_to_applications(
        db,
        user_id=active_user_id,
        apps=[app_row for app_row, _job in rows],
    )

    items: list[dict[str, object]] = []
    for app_row, job in rows:
        no_response = is_no_response(app_row.bewerbungsdatum, app_row.ergebnis, now)
        report_candidate = is_report_candidate(
            app_row.bewerbungsdatum,
            app_row.ergebnis,
            app_row.jobcenter_last_reported_at,
            app_row.jobcenter_last_reported_ergebnis,
            now,
        )
        if not report_candidate:
            continue

        current_ergebnis = app_row.ergebnis or ""
        previous_ergebnis = app_row.jobcenter_last_reported_ergebnis or ""
        is_changed = bool(app_row.jobcenter_last_reported_at) and current_ergebnis != previous_ergebnis
        items.append(
            {
                "id": app_row.id,
                "job_id": app_row.job_id,
                "bewerbungsdatum": format_date_de(app_row.bewerbungsdatum),
                "bewerbungsdatum_iso": format_date_iso(app_row.bewerbungsdatum),
                "unternehmen_name": app_row.unternehmen_name or job.company_name or "",
                "unternehmen_city": app_row.unternehmen_city or job.company_city or "",
                "ansprechpartner_name": app_row.ansprechpartner_name or "",
                "ansprechpartner_kontaktdaten": app_row.ansprechpartner_kontakt or "",
                "stellenbeschreibung_title": app_row.stellenbeschreibung_title or job.title or "",
                "art_der_bewerbung": app_row.art_der_bewerbung,
                "ergebnis": current_ergebnis,
                "link": _application_public_link(app_row, job),
                "no_response": no_response,
                "is_changed": is_changed,
                "previous_ergebnis": previous_ergebnis,
                "jobcenter_last_reported_at": format_date_de(app_row.jobcenter_last_reported_at),
                "_sort_ts": int(app_row.bewerbungsdatum.timestamp()) if app_row.bewerbungsdatum else 0,
            }
        )

    items.sort(key=lambda row: (row["_sort_ts"], row["id"]))
    for row in items:
        row.pop("_sort_ts", None)

    return {
        "items": items,
        "now_date_iso": format_date_iso(now),
    }
