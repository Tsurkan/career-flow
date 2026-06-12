from __future__ import annotations

import re

from app.services.profile_resume_import_core import (
    _EMAIL_RE,
    _NON_NAME_TOKENS,
    _PERSONAL_LABEL_KEYS,
    _PHONE_RE,
    _PROFILE_URL_RE,
    _ROLE_HINTS,
    _SECTION_KEYS,
    _URL_RE,
    ResumeImportResult,
    _clean_line,
    _norm_key,
    _trim_summary_tail,
)
from app.services.text_normalization import best_text_variant
from app.services.vacancy_fit import extract_terms


def _is_section_heading(line: str) -> bool:
    return _norm_key(line) in _SECTION_KEYS


def _split_sections(lines: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    sections: dict[str, list[str]] = {"intro": []}
    ordered: list[str] = []
    current = "intro"
    for line in lines:
        clean = _clean_line(line)
        if not clean:
            continue
        key = _SECTION_KEYS.get(_norm_key(clean))
        if key:
            current = key
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(clean)
        ordered.append(clean)
    return sections, ordered


def _parse_personal_data(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not lines:
        return out
    idx = 0
    while idx < len(lines):
        key = _PERSONAL_LABEL_KEYS.get(_norm_key(lines[idx]))
        if not key:
            idx += 1
            continue
        idx += 1
        values: list[str] = []
        while idx < len(lines):
            raw = lines[idx]
            if _PERSONAL_LABEL_KEYS.get(_norm_key(raw)):
                break
            if _is_section_heading(raw):
                break
            values.append(raw)
            idx += 1
        value = ", ".join(value for value in values if value)
        if value and key not in out:
            out[key] = value
    return out


def _city_from_text(raw: str) -> str:
    text = _clean_line(raw)
    if not text:
        return ""
    match = re.search(r"([A-Za-zÄÖÜäöüß .-]{2,}),\s*\d{4,5}\b", text)
    if match:
        return re.sub(r"\s+", " ", match.group(1)).strip()
    match = re.search(r"\b\d{4,5}\s+([A-Za-zÄÖÜäöüß .-]{2,})\b", text)
    if match:
        return re.sub(r"\s+", " ", match.group(1)).strip()
    return ""


def _country_from_text(raw: str) -> str:
    text = _clean_line(raw)
    if not text:
        return ""
    match = re.search(
        r"\b(Germany|Deutschland|Ukraine|Poland|Polen|Italy|Italien|Austria|Österreich|Osterreich|Oesterreich)\b",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return ""
    value = match.group(1).strip().lower()
    mapping = {
        "germany": "Germany",
        "deutschland": "Germany",
        "ukraine": "Ukraine",
        "poland": "Poland",
        "polen": "Poland",
        "italy": "Italy",
        "italien": "Italy",
        "austria": "Austria",
        "österreich": "Austria",
        "osterreich": "Austria",
        "oesterreich": "Austria",
    }
    return mapping.get(value, match.group(1).strip())


def _is_probable_name(line: str) -> bool:
    clean = _clean_line(line)
    if len(clean) < 5 or len(clean) > 64:
        return False
    if any(ch.isdigit() for ch in clean):
        return False
    words = [word for word in re.split(r"\s+", clean) if word]
    if len(words) < 2 or len(words) > 4:
        return False
    norm = _norm_key(clean)
    if norm in _NON_NAME_TOKENS:
        return False
    letter_ratio = sum(ch.isalpha() for ch in clean) / max(1, len(clean))
    if letter_ratio < 0.75:
        return False
    return True


def _pick_first_line(lines: list[str]) -> str:
    for line in lines:
        clean = _clean_line(line)
        if len(clean) < 3:
            continue
        if _EMAIL_RE.search(clean):
            continue
        if any(ch.isdigit() for ch in clean):
            continue
        if not _is_probable_name(clean):
            continue
        return clean.title()[:120]
    return ""


def _extract_summary(lines: list[str], ordered_lines: list[str], full_name: str) -> str:
    if full_name:
        target = _norm_key(full_name)
        for idx, line in enumerate(ordered_lines):
            if _norm_key(line) != target:
                continue
            selected_after_name: list[str] = []
            for candidate in ordered_lines[idx + 1 : idx + 8]:
                clean = _clean_line(candidate)
                if len(clean) < 30:
                    continue
                low = _norm_key(clean)
                if selected_after_name and any(
                    marker in low
                    for marker in ("schule", "universitat", "vhs", "gegenwartig", "cherson", "ukraine")
                ):
                    break
                selected_after_name.append(clean)
                joined_len = len(" ".join(selected_after_name))
                if joined_len >= 220 and clean.endswith((".", "!", "?")):
                    break
            joined = _trim_summary_tail("\n".join(selected_after_name).strip())
            if len(joined) >= 60:
                return joined[:1200]

    selected: list[str] = []
    for line in lines:
        clean = _clean_line(line)
        if len(clean) < 40:
            continue
        low = _norm_key(clean)
        if low.startswith(("education", "experience", "skills", "kontakt", "contact")):
            continue
        selected.append(clean)
        if len(" ".join(selected)) >= 220 and clean.endswith((".", "!", "?")):
            break
        if len(selected) >= 5:
            break
    return _trim_summary_tail("\n".join(selected))[:1200]


def _extract_roles(text: str) -> str:
    low = (text or "").lower()
    found: list[str] = []
    for role in _ROLE_HINTS:
        if role in low:
            found.append(role.replace("-", " ").title())
    dedup: list[str] = []
    for role in found:
        if role not in dedup:
            dedup.append(role)
    return ", ".join(dedup[:4])


def _extract_links(raw: str) -> str:
    links = _URL_RE.findall(raw)
    for match in _PROFILE_URL_RE.findall(raw):
        cleaned = (match or "").strip()
        if not cleaned:
            continue
        prefixed = cleaned if cleaned.lower().startswith("http") else f"https://{cleaned}"
        links.append(prefixed)
    dedup: list[str] = []
    seen: set[str] = set()
    for link in links:
        clean = (link or "").strip().rstrip(".,);")
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        dedup.append(clean)
    return ", ".join(dedup[:4])


def _extract_languages(sections: dict[str, list[str]], raw: str) -> str:
    alias_map = (
        ("deutsch", "Deutsch"),
        ("german", "Deutsch"),
        ("englisch", "Englisch"),
        ("english", "Englisch"),
        ("ukrainisch", "Ukrainisch"),
        ("ukrainian", "Ukrainisch"),
        ("russisch", "Russisch"),
        ("russian", "Russisch"),
    )

    def collect_from_text(lines: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for line in lines:
            low = _norm_key(line)
            if not low:
                continue
            for alias, canonical in alias_map:
                if re.search(rf"\b{re.escape(alias)}\b", low):
                    if canonical in seen:
                        continue
                    seen.add(canonical)
                    out.append(canonical)
        return out

    lines = sections.get("languages") or []
    picked = collect_from_text(lines[:40]) if lines else []
    if not picked:
        picked = collect_from_text((raw or "").splitlines()[:400])
    return ", ".join(picked[:6])


def _extract_skills_from_section(sections: dict[str, list[str]]) -> list[str]:
    out: list[str] = []
    for line in sections.get("skills") or []:
        parts = re.split(r"[,\u2022|;/]+", line)
        for part in parts:
            clean = _clean_line(part).strip(".")
            if len(clean) < 2 or len(clean) > 64:
                continue
            low = _norm_key(clean)
            if low in _NON_NAME_TOKENS:
                continue
            out.append(clean)
    dedup: list[str] = []
    seen: set[str] = set()
    for skill in out:
        key = skill.lower()
        if key in seen:
            continue
        seen.add(key)
        dedup.append(skill)
    return dedup[:40]


def _sanitize_skill_tokens(tokens: list[str]) -> list[str]:
    blocked = {"fahigkeiten", "personliche daten", "meine erfahrungen", "hobbys", "sprachen", "skills"}
    out: list[str] = []
    seen: set[str] = set()
    for raw in tokens:
        clean = _clean_line(raw).lower()
        clean = re.sub(r"\s+", " ", clean).strip()
        if len(clean) < 2 or len(clean) > 64:
            continue
        if len([part for part in clean.split(" ") if part]) > 4:
            continue
        if clean.startswith(("+", "http://", "https://", "www.")):
            continue
        if any(token in clean for token in ("github.com", "linkedin.com", "xing.com")):
            continue
        if re.search(r"\d{2,}", clean):
            continue
        if clean in blocked:
            continue
        if clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
    return out[:25]


def parse_resume_text(text: str) -> ResumeImportResult:
    raw = best_text_variant(text)
    lines = [line for line in raw.splitlines() if line]
    sections, ordered_lines = _split_sections(lines)
    personal = _parse_personal_data(sections.get("personal_data") or [])

    full_name = _clean_line(personal.get("name", "")) or _pick_first_line(ordered_lines[:40])
    email_match = _EMAIL_RE.search(raw)
    email = email_match.group(0) if email_match else ""
    phone_match = _PHONE_RE.search(personal.get("phone", "") or raw)
    phone = phone_match.group(1).strip() if phone_match else ""
    address_text = personal.get("address", "")
    birth_place_text = personal.get("birth_place", "")
    city = (
        _city_from_text(address_text)
        or _city_from_text(birth_place_text)
        or next((_city_from_text(line) for line in ordered_lines if _city_from_text(line)), "")
    )
    country = _country_from_text(address_text)
    if not country and address_text and re.search(r"\b\d{5}\b", address_text) and city:
        country = "Germany"
    if not country and not city:
        country = _country_from_text(birth_place_text)
    if not country:
        country = next((_country_from_text(line) for line in ordered_lines if _country_from_text(line)), "")
    links_text = _extract_links(raw)
    profile_lines = sections.get("profile") or []
    summary = _trim_summary_tail("\n".join(profile_lines).strip())[:1200] if profile_lines else _extract_summary(lines, ordered_lines, full_name)
    languages = _extract_languages(sections, raw)
    roles = _extract_roles(raw)

    section_skills = _extract_skills_from_section(sections)
    terms = [] if section_skills else extract_terms(raw, limit=220)
    merged_skills = section_skills + terms
    skill_candidates = _sanitize_skill_tokens(merged_skills)

    return ResumeImportResult(
        text=raw,
        full_name=full_name,
        email=email,
        phone=phone,
        city=city,
        country=country,
        links_text=links_text,
        summary_text=summary,
        languages_text=languages,
        target_roles_text=roles,
        skill_candidates=skill_candidates,
    )
