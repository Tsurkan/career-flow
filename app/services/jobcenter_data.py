"""app/services/jobcenter_data.py: Jobcenter data builder."""

from __future__ import annotations

from datetime import datetime

from app.models import Application
from app.services.application_status import NO_RESPONSE_DAYS, is_no_response


STATUS_LABELS = {
    "reply": "Antwort erhalten",
    "interview": "Vorstellungs-<br />gespraech",
    "interview_tech": "Tech-Interview",
    "offer": "Angebot",
    "rejected": "Absage",
    "follow_up_later": "Follow-up spaeter",
}

APPLICATION_TYPE_LABELS = {
    1: "Persoenlich",
    2: "Schriftlich",
    3: "Online /<br />Portal",
    4: "E-Mail",
}


def _status_label(ergebnis: str | None, *, no_response: bool) -> str:
    raw = (ergebnis or "").strip()
    status = STATUS_LABELS.get(raw, raw)
    if status:
        return status
    if no_response:
        return f"Keine Antwort<br />({NO_RESPONSE_DAYS} Tage)"
    return "Wartet auf Antwort"


def _art_label(art_raw: object) -> str:
    try:
        return APPLICATION_TYPE_LABELS.get(int(art_raw), str(art_raw or ""))
    except (TypeError, ValueError):
        return str(art_raw or "")


def _build_pdf_row(
    *,
    bewerbungsdatum: datetime | None,
    unternehmen_name: str | None,
    unternehmen_city: str | None,
    ansprechpartner_name: str | None,
    ansprechpartner_kontakt: str | None,
    stellenbeschreibung_title: str | None,
    art_der_bewerbung: object,
    ergebnis: str | None,
    no_response: bool,
) -> dict:
    contact_full = ansprechpartner_name or ""
    if ansprechpartner_kontakt:
        if contact_full:
            contact_full = f"{contact_full},<br />{ansprechpartner_kontakt}"
        else:
            contact_full = ansprechpartner_kontakt

    company = unternehmen_name or ""
    if unternehmen_city:
        if company:
            company = f"{company},<br /><i>{unternehmen_city}</i>"
        else:
            company = f"<i>{unternehmen_city}</i>"

    return {
        "bewerbungsdatum": bewerbungsdatum,
        "unternehmen_name": company,
        "ansprechpartner": contact_full,
        "stellenbeschreibung": stellenbeschreibung_title or "",
        "art_der_bewerbung": _art_label(art_der_bewerbung),
        "ergebnis": _status_label(ergebnis, no_response=no_response),
    }


def build_jobcenter_rows(apps: list[Application]) -> list[dict]:
    """Build rows for Jobcenter PDF from Application rows."""
    if not apps:
        return []

    rows: list[dict] = []
    apps_sorted = sorted(apps, key=lambda a: a.bewerbungsdatum or datetime.min)
    for app in apps_sorted:
        rows.append(
            _build_pdf_row(
                bewerbungsdatum=app.bewerbungsdatum,
                unternehmen_name=app.unternehmen_name,
                unternehmen_city=app.unternehmen_city,
                ansprechpartner_name=app.ansprechpartner_name,
                ansprechpartner_kontakt=app.ansprechpartner_kontakt,
                stellenbeschreibung_title=app.stellenbeschreibung_title,
                art_der_bewerbung=app.art_der_bewerbung,
                ergebnis=app.ergebnis,
                no_response=bool(is_no_response(app.bewerbungsdatum, app.ergebnis)),
            )
        )
    return rows


def build_jobcenter_rows_from_snapshots(rows: list[dict]) -> list[dict]:
    """Build rows for Jobcenter PDF from snapshot dictionaries."""
    if not rows:
        return []

    sorted_rows = sorted(rows, key=lambda row: row.get("bewerbungsdatum") or datetime.min)
    return [
        _build_pdf_row(
            bewerbungsdatum=row.get("bewerbungsdatum"),
            unternehmen_name=str(row.get("unternehmen_name") or ""),
            unternehmen_city=str(row.get("unternehmen_city") or ""),
            ansprechpartner_name=str(row.get("ansprechpartner_name") or ""),
            ansprechpartner_kontakt=str(row.get("ansprechpartner_kontakt") or ""),
            stellenbeschreibung_title=str(row.get("stellenbeschreibung_title") or ""),
            art_der_bewerbung=row.get("art_der_bewerbung"),
            ergebnis=str(row.get("ergebnis") or ""),
            no_response=bool(row.get("no_response")),
        )
        for row in sorted_rows
    ]
