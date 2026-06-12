from __future__ import annotations

from datetime import date
import json
from json import JSONDecodeError
import re
from typing import Optional

from app.models import CandidateProfile, Job, JobContact
from app.services.job_contacts import get_user_job_contact
from app.web.cover_letter_pdf import render_cover_letter_model_pdf_result_from_template


def _split_letter_paragraphs(text: str) -> list[str]:
    clean = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return []
    return [part.strip() for part in re.split(r"\n\s*\n+", clean) if part.strip()]


def _contact_salutation(contact_name: str) -> str:
    clean = re.sub(r"\s+", " ", str(contact_name or "").strip())
    return f"Guten Tag {clean}," if clean else ""


def _paragraphs_with_contact_salutation(paragraphs: list[str], contact_name: str) -> list[str]:
    salutation = _contact_salutation(contact_name)
    if not salutation:
        return paragraphs
    rows = list(paragraphs or [])
    if not rows:
        return [salutation]
    first = rows[0].strip()
    low = first.lower()
    generic = (
        low.startswith("sehr geehrte damen und herren")
        or low.startswith("sehr geehrte/r")
        or (low.startswith("sehr geehrte ") and "damen und herren" in low)
        or low.startswith("guten tag,")
        or low == "guten tag"
    )
    if generic:
        rows[0] = salutation
    return rows


def _builder_personal_values(profile: Optional[CandidateProfile]) -> dict[str, str]:
    raw = str(getattr(profile, "resume_builder_payload_json", "") or "").strip()
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    values: dict[str, str] = {}
    for block in payload.get("blocks") or []:
        if not isinstance(block, dict) or str(block.get("section") or "") != "personal":
            continue
        for item in block.get("items") or []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or item.get("label") or "").strip().lower()
            value = str(item.get("value") or "").strip()
            if key and value:
                values[key] = value
    return values


def _pick_personal_value(values: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = str(values.get(key) or "").strip()
        if value:
            return value
    return ""


def _sender_lines(profile: Optional[CandidateProfile]) -> list[str]:
    if not profile:
        return ["Candidate"]
    values = _builder_personal_values(profile)
    name = str(getattr(profile, "full_name", "") or "").strip() or _pick_personal_value(values, "name") or "Candidate"
    address = _pick_personal_value(values, "address", "adresse", "anschrift")
    city = str(getattr(profile, "city", "") or "").strip() or _pick_personal_value(values, "city", "standort", "location")
    email = str(getattr(profile, "email", "") or "").strip() or _pick_personal_value(values, "email", "e-mail")
    phone = str(getattr(profile, "phone", "") or "").strip() or _pick_personal_value(values, "phone", "telefon", "mobil")
    lines = [name]
    if address:
        lines.append(address)
    if city and city != address:
        lines.append(city)
    if email:
        lines.append(email)
    if phone:
        lines.append(phone)
    return lines


def _sender_return_line(profile: Optional[CandidateProfile]) -> str:
    lines = _sender_lines(profile)
    if not lines:
        return ""
    values = _builder_personal_values(profile)
    name = lines[0]
    address = _pick_personal_value(values, "address", "adresse", "anschrift")
    city = str(getattr(profile, "city", "") or "").strip() if profile else ""
    city = city or _pick_personal_value(values, "city", "standort", "location")
    return " - ".join(line for line in (name, address, city) if line)


def get_primary_job_contact(db, job_id: int) -> JobContact | None:
    return get_user_job_contact(db, job_id=int(job_id))


def _recipient_lines(job: Job, job_contact: Optional[JobContact] = None) -> list[str]:
    company = str(getattr(job, "company_name", "") or "").strip()
    city = str(getattr(job, "company_city", "") or "").strip()
    contact_name = str(getattr(job_contact, "name", "") or "").strip() if job_contact else ""
    contact_line = f"z. Hd. {contact_name}" if contact_name else ""
    return [line for line in (company, contact_line, city) if line]


def build_cover_letter_pdf_render_model(
    *,
    text: str,
    profile: Optional[CandidateProfile],
    job: Job,
    job_contact: Optional[JobContact] = None,
) -> dict:
    person_name = str(getattr(profile, "full_name", "") or "").strip() or "Candidate"
    job_title = str(getattr(job, "title", "") or "").strip()
    company = str(getattr(job, "company_name", "") or "").strip()
    city = str(getattr(job, "company_city", "") or "").strip()
    subject = f"Bewerbung als {job_title}" if job_title else "Bewerbung"
    if company:
        subject = f"{subject} bei {company}"
    contact_name = str(getattr(job_contact, "name", "") or "").strip() if job_contact else ""
    paragraphs = _paragraphs_with_contact_salutation(_split_letter_paragraphs(text), contact_name)
    return {
        "person_name": person_name,
        "sender_lines": _sender_lines(profile),
        "sender_return_line": _sender_return_line(profile),
        "company": company,
        "company_city": city,
        "recipient_lines": _recipient_lines(job, job_contact=job_contact),
        "contact_name": contact_name,
        "place_date": f"{str(getattr(profile, 'city', '') or '').strip() or city}, {date.today():%d.%m.%Y}",
        "job_title": job_title,
        "subject": subject,
        "paragraphs": paragraphs,
    }


def render_cover_letter_pdf_result(
    *,
    model: dict,
    title: str,
) -> dict:
    return render_cover_letter_model_pdf_result_from_template(
        model=model,
        document_title=title,
        template_name="cover_letter_document.html",
    )
