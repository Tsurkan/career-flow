from __future__ import annotations

import json
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Optional


_SECTION_ALIASES = {
    "personal": ("persoenliche daten", "personliche daten", "kontakt", "personal data"),
    "profile": ("persoenliches profil", "personliches profil", "profil", "profile", "summary"),
    "skills": ("faehigkeiten", "fahigkeiten", "skills", "technische schwerpunkte"),
    "courses": ("kurse", "weiterbildungen", "courses"),
    "soft_skills": ("soft skills",),
    "hobbies": ("hobbys", "hobbies"),
    "languages": ("sprachen", "languages", "sprachkenntnisse"),
    "experience": ("meine erfahrungen", "berufserfahrung", "experience"),
    "education": ("bildung", "ausbildung", "education"),
}

_DEFAULT_BLOCKS = (
    ("personal", "Persönliche Daten", "personal"),
    ("skills", "Fähigkeiten", "list"),
    ("courses", "Kurse", "list"),
    ("soft_skills", "Soft Skills", "list"),
    ("hobbies", "Hobbys", "list"),
    ("languages", "Sprachen", "languages"),
    ("profile", "Persönliches Profil", "paragraph"),
    ("experience", "Meine Erfahrungen", "timeline"),
    ("education", "Bildung", "timeline"),
)

_PERSONAL_LABEL_ALIASES = (
    "name",
    "adresse",
    "telefonnummer",
    "telefon",
    "e-mail-adresse",
    "email",
    "geburtsdatum",
    "geburtsort",
    "geschlecht",
    "fuehrerschein",
    "fuhrerschein",
    "familienstand",
)


class BuilderRevisionConflict(RuntimeError):
    pass


def _norm(text: str) -> str:
    base = (text or "").strip().lower()
    if not base:
        return ""
    base = unicodedata.normalize("NFKD", base)
    base = base.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", base)


def _clean_line(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    clean = clean.replace("\x00", "")
    clean = re.sub(r"\s*@\s*", "@", clean)
    return clean


def _strip_bullet(text: str) -> str:
    return re.sub(r"^[-*\u2022]\s*", "", (text or "").strip())


def _is_heading(line: str) -> bool:
    clean = _clean_line(line)
    if not clean:
        return False
    if "," in clean:
        return False
    if any(ch.isdigit() for ch in clean):
        return False
    words = [word for word in re.split(r"\s+", clean) if word]
    if len(words) > 5:
        return False
    if clean.endswith(":") and len(clean) <= 72 and not re.match(r"^[-*\u2022]", clean):
        return True
    return bool(clean.isupper() and 3 <= len(clean) <= 48)


def _looks_like_date(line: str) -> bool:
    clean = _strip_bullet(line)
    if len(clean) > 48:
        return False
    if re.search(r"\b\d{4}\b", clean) and re.search(r"[-\u2013\u2014]", clean):
        return True
    return False


def _section_from_heading(title: str) -> str:
    norm_title = _norm(title)
    if not norm_title:
        return "custom"

    for section, aliases in _SECTION_ALIASES.items():
        for alias in aliases:
            norm_alias = _norm(alias)
            if norm_alias and norm_alias == norm_title:
                return section

    candidates: list[tuple[int, str]] = []
    for section, aliases in _SECTION_ALIASES.items():
        for alias in aliases:
            norm_alias = _norm(alias)
            if not norm_alias:
                continue
            if re.search(rf"\b{re.escape(norm_alias)}\b", norm_title):
                candidates.append((len(norm_alias), section))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    return "custom"


def _split_items(lines: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in lines:
        clean = _strip_bullet(raw)
        if not clean:
            continue
        chunks = [clean]
        if re.search(r"[,;|]", clean):
            chunks = [token.strip() for token in re.split(r"[,;|]+", clean)]
        for token in chunks:
            item = _clean_line(token)
            if len(item) < 2:
                continue
            key = _norm(item)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(item)
    return out


def _split_skill_items(lines: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in lines:
        clean = _strip_bullet(raw)
        if not clean:
            continue
        chunks = [clean]
        if re.search(r"[,;|:]", clean):
            chunks = [token.strip() for token in re.split(r"[,;|:]+", clean)]
        for token in chunks:
            item = _clean_line(token)
            if len(item) < 2:
                continue
            key = _norm(item)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(item)
    return out


def split_skill_items(lines: list[str]) -> list[str]:
    return _split_skill_items(lines)


def _language_level_display(value) -> str:
    if value in (None, ""):
        return ""
    text = _clean_line(str(value))
    if not text:
        return ""
    if text.isdigit():
        level = max(0, min(5, int(text)))
        return f"Level {level}/5" if level > 0 else ""
    return text


def _language_level_from_hint(hint: str) -> int:
    low = _norm(hint)
    if not low:
        return 0
    if any(x in low for x in ("c2", "native", "muttersprach", "experte", "expert", "fluent")):
        return 5
    if any(x in low for x in ("c1", "advanced", "verhandlungssicher", "sehr gut")):
        return 4
    if any(x in low for x in ("b2", "intermediate", "gut", "geschickt", "fortgeschritten")):
        return 3
    if "b1" in low:
        return 2
    if any(x in low for x in ("a1", "a2", "basic", "grund", "anfanger")):
        return 1
    return 0


def _block_map(payload: dict) -> dict[str, dict]:
    return {
        str(block.get("section") or ""): block
        for block in (payload.get("blocks") or [])
        if isinstance(block, dict)
    }


def _payload_has_content(payload: Optional[dict]) -> bool:
    if not isinstance(payload, dict):
        return False
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        return False
    for block in blocks:
        if not isinstance(block, dict):
            continue
        items = block.get("items")
        if isinstance(items, list) and items:
            return True
    return False


def default_builder_payload() -> dict:
    blocks = []
    for section, title, kind in _DEFAULT_BLOCKS:
        blocks.append(
            {
                "id": uuid.uuid4().hex,
                "section": section,
                "title": title,
                "kind": kind,
                "items": [],
            }
        )
    return {"version": 1, "blocks": blocks, "updated_at": datetime.now(timezone.utc).isoformat()}


def _unique_preserve(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        clean = _clean_line(raw)
        if not clean:
            continue
        key = _norm(clean)
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def _canonical_personal_key(label: str) -> str:
    key = _norm(label)
    if not key:
        return ""
    key = re.sub(r"[^a-z0-9]+", "", key)
    mapping = {
        "name": "name",
        "email": "email",
        "emailadresse": "email",
        "eemailadresse": "email",
        "mail": "email",
        "phone": "phone",
        "telefon": "phone",
        "telefonnummer": "phone",
        "targetrole": "target_role",
        "zielposition": "target_role",
        "position": "target_role",
        "adresse": "address",
        "anschrift": "address",
        "address": "address",
        "geburtsdatum": "birth_date",
        "birthdate": "birth_date",
        "geburtsort": "birth_place",
        "birthplace": "birth_place",
        "geschlecht": "gender",
        "gender": "gender",
        "fuhrerschein": "driving_license",
        "fuehrerschein": "driving_license",
        "drivinglicense": "driving_license",
        "familienstand": "marital_status",
        "maritalstatus": "marital_status",
        "city": "city",
        "ort": "city",
        "standort": "city",
        "wohnort": "city",
        "country": "country",
        "website": "website",
        "linkedin": "linkedin",
    }
    return mapping.get(key, key)


def _dedupe_personal_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    seen_raw: set[str] = set()
    canonical_idx: dict[str, int] = {}

    for raw in lines:
        line = _clean_line(raw)
        if not line:
            continue
        match = re.match(r"^([^:]{1,64}):\s*(.+)$", line)
        if not match:
            if line not in seen_raw:
                seen_raw.add(line)
                out.append(line)
            continue

        key = _clean_line(match.group(1))
        value = _clean_line(match.group(2))
        if not key or not value:
            continue
        normalized_line = f"{key}: {value}"
        canonical = _canonical_personal_key(key)
        if canonical:
            idx = canonical_idx.get(canonical)
            if idx is not None:
                out[idx] = normalized_line
                continue
            canonical_idx[canonical] = len(out)

        if normalized_line in seen_raw:
            continue
        seen_raw.add(normalized_line)
        out.append(normalized_line)

    return out


def _copy_payload(payload: dict | None) -> dict:
    try:
        return json.loads(json.dumps(payload if isinstance(payload, dict) else {}, ensure_ascii=False))
    except (TypeError, ValueError):
        return {}


def _ensure_block(payload: dict, *, section: str, title: str, kind: str) -> dict:
    block = _block_map(payload).get(section)
    if isinstance(block, dict):
        if not isinstance(block.get("items"), list):
            block["items"] = []
        return block
    block = {
        "id": uuid.uuid4().hex,
        "section": section,
        "title": title,
        "kind": kind,
        "items": [],
    }
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        blocks = []
        payload["blocks"] = blocks
    blocks.append(block)
    return block


def _personal_lines(items: list) -> list[str]:
    lines: list[str] = []
    for raw in items:
        if isinstance(raw, dict):
            label = _clean_line(str(raw.get("label") or ""))
            value = _clean_line(str(raw.get("value") or ""))
            if value:
                lines.append(f"{label}: {value}" if label else value)
            continue
        clean = _clean_line(str(raw))
        if clean:
            lines.append(clean)
    return lines


def _upsert_personal_line(lines: list[str], label: str, value: str) -> list[str]:
    clean_value = _clean_line(value)
    if not clean_value:
        return lines
    canonical = _canonical_personal_key(label)
    replacement = f"{label}: {clean_value}"
    out = list(lines)
    for idx, line in enumerate(out):
        match = re.match(r"^([^:]{1,64}):\s*(.+)$", _clean_line(line))
        if not match:
            continue
        existing_label = _clean_line(match.group(1))
        if _canonical_personal_key(existing_label) == canonical:
            out[idx] = replacement
            return _dedupe_personal_lines(out)
    out.append(replacement)
    return _dedupe_personal_lines(out)
