from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.services.time_utils import utc_now_naive


NO_RESPONSE_DAYS = 21


def normalize_ergebnis(val: Optional[str]) -> str:
    s = (val or "").strip().lower()
    if not s:
        return ""
    if s in ("reply", "response", "kontakt"):
        return "reply"
    if s in ("interview", "interview_tech") or "interview" in s or "gespr" in s:
        return "interview"
    if s == "offer" or "offer" in s or "angebot" in s:
        return "offer"
    if s in ("rejected", "absage") or "absage" in s or "rejected" in s:
        return "rejected"
    return "other"


def is_no_response(
    bewerbungsdatum: Optional[datetime],
    ergebnis: Optional[str],
    now: Optional[datetime] = None,
) -> bool:
    if ergebnis:
        return False
    if not bewerbungsdatum:
        return False
    now = now or utc_now_naive()
    return (now - bewerbungsdatum).days >= NO_RESPONSE_DAYS


def is_report_candidate(
    bewerbungsdatum: Optional[datetime],
    ergebnis: Optional[str],
    last_reported_at: Optional[datetime],
    last_reported_ergebnis: Optional[str],
    now: Optional[datetime] = None,
) -> bool:
    if not bewerbungsdatum:
        return False
    if last_reported_at is None:
        return True
    current = (ergebnis or "").strip()
    last = (last_reported_ergebnis or "").strip()
    return current != last
