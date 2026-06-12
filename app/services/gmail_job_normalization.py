from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

from app.services.ingest_primitives import to_float as _to_float
from app.services.ingest_primitives import to_str as _to_str
from app.services.scoring import (
    extract_tags,
    guess_language,
    guess_seniority,
    is_excluded,
    score_job,
)
from app.services.text_clean import clean_html_text


def detect_provider(sender: str, subject: str, links: list[str]) -> str:
    sender_low = (sender or "").lower()
    subject_low = (subject or "").lower()
    joined_links = " ".join((links or [])).lower()

    if "stepstone" in sender_low or "stepstone" in subject_low:
        return "stepstone_email"
    if "indeed" in sender_low or "indeed" in subject_low:
        return "indeed_email"
    if "stepstone" in joined_links:
        return "stepstone_email"
    if "indeed" in joined_links:
        return "indeed_email"
    return ""


def parse_title_company_location(
    text: str,
    *,
    subject_hint: str,
    provider: str,
) -> tuple[str, str, Optional[str]]:
    clean = re.sub(r"\s+", " ", (text or "")).strip(" -|\u2022")
    title = clean
    company = ""
    location = None

    for sep in (" - ", " | ", " \u2022 "):
        parts = [p.strip() for p in clean.split(sep) if p.strip()]
        if len(parts) >= 2:
            title = parts[0]
            company = parts[1]
            if len(parts) >= 3:
                location = parts[2]
            break

    if len(title) < 3:
        title = (subject_hint or "").strip()
    if len(title) < 3:
        title = "Backend vacancy"

    if not company:
        company = "Stepstone" if provider == "stepstone_email" else "Indeed"

    return title[:255], company[:255], _to_str(location, 255)


def normalize_gmail_job(provider: str, meta: dict, candidate: dict[str, Any]) -> dict:
    raw_link = _to_str(candidate.get("url"), None) or ""
    link = _to_str(candidate.get("resolved_url"), None) or raw_link
    label = _to_str(candidate.get("label"), 512) or ""

    title = _to_str(candidate.get("title"), 255)
    company = _to_str(candidate.get("company"), 255)
    location = _to_str(candidate.get("location"), 255)
    if not title or not company:
        title, company, parsed_location = parse_title_company_location(
            label,
            subject_hint=meta.get("subject") or "",
            provider=provider,
        )
        if not location:
            location = parsed_location

    plain = _to_str(meta.get("plain_text"), None) or ""
    html = _to_str(meta.get("html_text"), None) or ""
    description_raw = _to_str(candidate.get("snippet"), None) or plain or re.sub(r"<[^>]+>", " ", html)
    description = clean_html_text(description_raw)
    if len(description) > 12000:
        description = description[:12000]

    blob = f"{title}\n{company}\n{location or ''}\n{description}"
    tags = extract_tags(blob)

    source_meta = {
        "origin_message_id": meta.get("message_id"),
        "gmail_message_id": meta.get("gmail_message_id"),
        "gmail_thread_id": meta.get("gmail_thread_id"),
        "sender": meta.get("sender"),
        "received_at": meta.get("date_dt").isoformat(timespec="seconds") if meta.get("date_dt") else "",
        "mail_subject": meta.get("subject"),
        "extracted_link": raw_link,
    }
    if link and link != raw_link:
        source_meta["resolved_link"] = link
    if candidate.get("posted_age_text"):
        source_meta["posted_age_text"] = candidate.get("posted_age_text")
    if candidate.get("snippet"):
        source_meta["snippet"] = candidate.get("snippet")
    links = meta.get("links") or []
    if links:
        source_meta["extracted_links"] = links[:20]

    external_key = (
        f"{provider}|{meta.get('gmail_message_id') or meta.get('message_id')}|{link}"
    )
    external_id = hashlib.sha1(external_key.encode("utf-8")).hexdigest()

    remote_hint = "\n".join(
        [
            _to_str(label, None) or "",
            _to_str(candidate.get("location"), None) or "",
            _to_str(meta.get("subject"), None) or "",
            _to_str(link, None) or "",
        ]
    )
    is_remote = int(candidate.get("is_remote") or 0)
    if is_remote not in (0, 1):
        is_remote = 0
    if is_remote == 0:
        is_remote = (
            1
            if re.search(
                r"\b(remote|homeoffice|home office|hybrid)\b",
                remote_hint,
                flags=re.IGNORECASE,
            )
            else 0
        )
    return {
        "source": provider,
        "external_id": external_id,
        "title": title,
        "company_name": company,
        "company_city": location,
        "location_text": location,
        "country": "DE",
        "is_remote": is_remote,
        "url": _to_str(link, None),
        "description_text": description or None,
        "description_html": html or None,
        "salary_text": _to_str(candidate.get("salary_text"), 255),
        "source_meta": source_meta,
        "language_guess": guess_language(blob),
        "seniority_guess": guess_seniority(title),
        "employment_type_guess": _to_str(candidate.get("employment_type_guess"), 32),
        "tags_json": json.dumps(tags, ensure_ascii=False) if tags else None,
        "score": _to_float(score_job(blob), 0.0),
        "published_at": meta.get("date_dt"),
        "is_excluded": 1 if is_excluded(title) else 0,
        "is_recruiter_guess": 0,
        "is_zeitarbeit_guess": 0,
        "is_pav_guess": 0,
    }
