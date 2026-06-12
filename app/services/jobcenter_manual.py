from __future__ import annotations

from datetime import datetime

from app.models import Application, Job, JobAction
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.url_security import safe_external_http_url
from app.services.user_context import get_active_user_id
from app.services.user_jobs import assign_job_to_active_user


RESULT_ACTION_TYPES = {
    "reply": "reply",
    "interview": "interview",
    "offer": "offer",
    "rejected": "rejected",
}


def parse_manual_date(value: str | None) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        return None


def parse_application_type(value: str | None) -> int:
    raw = str(value or "").strip()
    if raw.isdigit():
        parsed = int(raw)
        if parsed in (1, 2, 3, 4):
            return parsed
    return 4


def create_manual_jobcenter_application(
    db,
    *,
    form_payload: dict[str, str],
) -> tuple[Job, Application]:
    user_id = get_active_user_id(db)
    now = utc_now_naive()
    bewerbungsdatum = parse_manual_date(form_payload.get("bewerbungsdatum")) or now

    company = str(form_payload.get("unternehmen_name") or "").strip()
    city = str(form_payload.get("unternehmen_city") or "").strip()
    title = str(form_payload.get("stellenbeschreibung_title") or "").strip()
    link = safe_external_http_url(form_payload.get("link"))
    contact_name = str(form_payload.get("ansprechpartner_name") or "").strip()
    contact_kontakt = str(form_payload.get("ansprechpartner_kontakt") or "").strip()
    ergebnis = str(form_payload.get("ergebnis") or "").strip() or None
    art = parse_application_type(form_payload.get("art_der_bewerbung"))

    fingerprint = make_fingerprint(company, title)
    if db.query(Job.id).filter(Job.fingerprint == fingerprint).first():
        fingerprint = make_fingerprint(company, f"{title} {now.isoformat(timespec='seconds')}")

    job = Job(
        source="user_added",
        external_id=None,
        fingerprint=fingerprint,
        title=title,
        company_name=company,
        company_city=city or None,
        company_site=None,
        location_text=city or None,
        country="DE",
        is_remote=0,
        distance_km=None,
        url=link or None,
        description_text=None,
        description_html=None,
        salary_text=None,
        source_meta_json=None,
        language_guess=None,
        seniority_guess=None,
        employment_type_guess=None,
        tags_json=None,
        score=0.0,
        published_at=None,
        first_seen_at=now,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )
    db.add(job)
    db.flush()
    assign_job_to_active_user(db, job_id=job.id)

    app_row = Application(
        job_id=job.id,
        user_id=user_id,
        bewerbungsdatum=bewerbungsdatum,
        unternehmen_name=company,
        unternehmen_city=city or None,
        stellenbeschreibung_title=title,
        art_der_bewerbung=art,
        ergebnis=ergebnis,
        ergebnis_datum=(now if ergebnis else None),
        ansprechpartner_name=contact_name or None,
        ansprechpartner_kontakt=contact_kontakt or None,
        quelle="user_added",
        link=link or None,
    )
    db.add(app_row)

    if ergebnis:
        action_type = RESULT_ACTION_TYPES.get(ergebnis)
        if action_type:
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=user_id,
                    action_type=action_type,
                    action_at=now,
                )
            )

    return job, app_row


def update_jobcenter_application(
    db,
    *,
    app_id: int,
    form_payload,
) -> Application | None:
    user_id = get_active_user_id(db)
    app_row = (
        db.query(Application)
        .filter(
            Application.id == app_id,
            Application.user_id == user_id,
        )
        .first()
    )
    if not app_row:
        return None

    if "ansprechpartner_name" in form_payload:
        app_row.ansprechpartner_name = str(form_payload.get("ansprechpartner_name", "") or "").strip() or None
    if "ansprechpartner_kontakt" in form_payload:
        app_row.ansprechpartner_kontakt = str(form_payload.get("ansprechpartner_kontakt", "") or "").strip() or None

    if "art_der_bewerbung" in form_payload:
        app_row.art_der_bewerbung = parse_application_type(form_payload.get("art_der_bewerbung"))

    if "bewerbungsdatum" in form_payload:
        bewerbungsdatum = parse_manual_date(form_payload.get("bewerbungsdatum"))
        if bewerbungsdatum is not None:
            app_row.bewerbungsdatum = bewerbungsdatum

    if "ergebnis" in form_payload:
        old_ergebnis = app_row.ergebnis or ""
        new_ergebnis = str(form_payload.get("ergebnis", "") or "").strip() or None
        app_row.ergebnis = new_ergebnis

        if (new_ergebnis or "") != old_ergebnis:
            if new_ergebnis:
                now = utc_now_naive()
                app_row.ergebnis_datum = now
                action_type = RESULT_ACTION_TYPES.get(new_ergebnis)
                if action_type:
                    db.add(
                        JobAction(
                            job_id=app_row.job_id,
                            user_id=user_id,
                            action_type=action_type,
                            action_at=now,
                        )
                    )
            else:
                app_row.ergebnis_datum = None

    return app_row
