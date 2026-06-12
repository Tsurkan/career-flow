from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.services.text_normalization import (
    best_text_variant,
    clean_text_basic,
)


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(\+\d[\d\s()./-]{6,}\d)")
_URL_RE = re.compile(r"\bhttps?://[^\s)]+")
_PROFILE_URL_RE = re.compile(
    r"\b(?:https?://)?(?:www\.)?"
    r"(linkedin\.com/[^\s,;]+|github\.com/[^\s,;]+|xing\.com/profile/[^\s,;]+)\b",
    re.IGNORECASE,
)

_SECTION_KEYS: dict[str, str] = {
    "fahigkeiten": "skills",
    "faehigkeiten": "skills",
    "kompetenzen": "skills",
    "skills": "skills",
    "personliches profil": "profile",
    "persoenliches profil": "profile",
    "profil": "profile",
    "soft skills": "soft_skills",
    "sprachen": "languages",
    "hobbys": "hobbies",
    "hobbies": "hobbies",
    "personliche daten": "personal_data",
    "persoenliche daten": "personal_data",
    "personal data": "personal_data",
    "kontakt": "personal_data",
    "meine erfahrungen": "experience",
    "berufserfahrung": "experience",
    "experience": "experience",
    "bildung": "education",
    "ausbildung": "education",
    "education": "education",
    "kurse": "courses",
    "certifications": "courses",
}

_PERSONAL_LABEL_KEYS: dict[str, str] = {
    "name": "name",
    "adresse": "address",
    "telefonnummer": "phone",
    "telefon": "phone",
    "e-mail-adresse": "email",
    "email": "email",
    "geburtsdatum": "birth_date",
    "geburtsort": "birth_place",
    "geschlecht": "gender",
    "fuhrerschein": "driving_license",
    "familienstand": "marital_status",
}

_NON_NAME_TOKENS = {
    "fahigkeiten",
    "faehigkeiten",
    "skills",
    "personliche daten",
    "persoenliche daten",
    "meine erfahrungen",
    "bildung",
    "ausbildung",
    "kurse",
    "sprachen",
    "hobbys",
    "soft skills",
}

_ROLE_HINTS = (
    "backend-entwickler",
    "softwareentwickler",
    "java entwickler",
    "python entwickler",
    "systemadministrator",
    "backend engineer",
    "software engineer",
    "python developer",
    "java developer",
    "data engineer",
    "devops engineer",
    "platform engineer",
)


@dataclass
class ResumeImportResult:
    text: str
    full_name: str
    email: str
    phone: str
    city: str
    country: str
    links_text: str
    summary_text: str
    languages_text: str
    target_roles_text: str
    skill_candidates: list[str]


def _month_token_pattern() -> str:
    return (
        r"(?:Jan\.?|Feb\.?|März|Marz|Apr\.?|Mai|Juni|Juli|Aug\.?|Sep\.?|Okt\.?|"
        r"Nov\.?|Dez\.?|Gegenwärtig|Gegenwartig)"
    )


def _norm_heading_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").strip().lower())
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _norm_key(value: str) -> str:
    text = (value or "").strip().lower()
    if not text:
        return ""
    text = best_text_variant(text)
    text = unicodedata.normalize("NFKD", text)
    text = text.replace("ß", "ss")
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w\s-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _clean_line(value: str) -> str:
    return clean_text_basic(value)


def _trim_summary_tail(value: str) -> str:
    raw = (value or "").strip()
    tail = re.search(r"([.!?])\s+[A-Za-zÄÖÜäöüß]{1,12}(?:\s+[A-Za-zÄÖÜäöüß]{1,12})?\s*$", raw)
    if tail:
        raw = raw[: tail.start(1) + 1]
    lines = [line for line in raw.splitlines() if line.strip()]
    if not lines:
        return ""
    while lines:
        last = lines[-1].strip()
        if not last:
            lines.pop()
            continue
        if last.endswith((".", "!", "?")):
            break
        if len(last) < 30:
            lines.pop()
            continue
        words = [w for w in re.split(r"\s+", last) if w]
        last_word = re.sub(r"[^\wäöüß-]", "", words[-1].lower()) if words else ""
        if last_word in {"in", "und", "mit", "fur", "zur", "am", "im"}:
            lines.pop()
            continue
        break
    cleaned = "\n".join(lines).strip()
    if cleaned and not cleaned.endswith((".", "!", "?")):
        last_punct = max(cleaned.rfind("."), cleaned.rfind("!"), cleaned.rfind("?"))
        if last_punct >= 80:
            cleaned = cleaned[: last_punct + 1].strip()
    return cleaned
