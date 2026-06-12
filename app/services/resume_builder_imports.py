from __future__ import annotations

import re
import uuid
from typing import Optional

from app.models import CandidateDocument, CandidateProfile
from app.services.resume_builder_core import (
    _PERSONAL_LABEL_ALIASES,
    _block_map,
    _clean_line,
    _is_heading,
    _looks_like_date,
    _norm,
    _section_from_heading,
    _split_items,
    _strip_bullet,
    default_builder_payload,
    split_skill_items,
)


def _parse_cv_lines(text: str) -> tuple[dict[str, str], list[tuple[str, list[str]]]]:
    key_values: dict[str, str] = {}
    sections: list[tuple[str, list[str]]] = []
    current_title = "Persönliches Profil"
    current_lines: list[str] = []
    sections_started = False

    for raw in (text or "").splitlines():
        line = _clean_line(raw)
        if not line:
            continue

        key_match = re.match(r"^([^:]{1,42}):\s*(.+)$", line)
        if key_match and not sections_started:
            key = key_match.group(1).strip()
            value = key_match.group(2).strip()
            if key and value:
                key_values[key] = value
                continue

        if _is_heading(line):
            sections_started = True
            if current_lines:
                sections.append((current_title, current_lines))
            current_title = (line[:-1].strip() if line.endswith(":") else line) or "Section"
            current_lines = []
            continue

        current_lines.append(line)

    if current_lines:
        sections.append((current_title, current_lines))
    return key_values, sections


def _parse_personal_items(lines: list[str]) -> list[str]:
    out: list[str] = []
    label_keys = {_norm(label) for label in _PERSONAL_LABEL_ALIASES}
    idx = 0
    while idx < len(lines):
        label = _clean_line(lines[idx])
        if not label:
            idx += 1
            continue
        label_key = _norm(label)
        if label_key not in label_keys:
            idx += 1
            continue
        idx += 1
        values: list[str] = []
        while idx < len(lines):
            probe = _clean_line(lines[idx])
            if not probe:
                idx += 1
                continue
            if _norm(probe) in label_keys:
                break
            values.append(probe.strip(" ,"))
            idx += 1
        if values:
            out.append(f"{label}: {', '.join(values)}")
        else:
            out.append(label)
    return out


def _parse_timeline(lines: list[str]) -> list[dict]:
    items: list[dict] = []
    current: Optional[dict] = None

    for raw in lines:
        line = _clean_line(raw)
        if not line:
            continue
        bullet = bool(re.match(r"^[-*\u2022]\s*", line))
        clean = _strip_bullet(line)
        if not clean:
            continue

        if _looks_like_date(clean):
            if current:
                items.append(current)
            current = {"date": clean, "title": "", "subtitle": "", "bullets": []}
            continue

        if current is None:
            current = {"date": "", "title": "", "subtitle": "", "bullets": []}

        if bullet:
            current["bullets"].append(clean)
            continue
        if not current.get("title"):
            current["title"] = clean
            continue
        if not current.get("subtitle"):
            current["subtitle"] = clean
            continue
        current["bullets"].append(clean)

    if current:
        items.append(current)

    out: list[dict] = []
    for row in items:
        title = (row.get("title") or "").strip()
        bullets = [str(x).strip() for x in (row.get("bullets") or []) if str(x).strip()]
        if not title and bullets:
            title = bullets[0]
            bullets = bullets[1:]
        if not title:
            continue
        out.append(
            {
                "id": uuid.uuid4().hex,
                "date": (row.get("date") or "").strip(),
                "title": title,
                "subtitle": (row.get("subtitle") or "").strip(),
                "bullets": bullets,
            }
        )
    return out


def _parse_languages(lines: list[str], raw_text_hint: str = "") -> list[dict]:
    values = _split_items(lines)
    if not values and raw_text_hint:
        values = _split_items([raw_text_hint])
    out: list[dict] = []
    for token in values[:12]:
        low = _norm(token)
        level = 3
        if any(x in low for x in ("c2", "native", "muttersprach", "fluent", "experte")):
            level = 5
        elif any(x in low for x in ("c1", "advanced", "verhandlungssicher", "sehr gut")):
            level = 4
        elif any(x in low for x in ("b2", "intermediate", "gut", "geschickt")):
            level = 3
        elif "b1" in low:
            level = 2
        elif any(x in low for x in ("a1", "a2", "basic", "grund")):
            level = 1
        name = re.sub(r"\b(A1|A2|B1|B2|C1|C2)\b", "", token, flags=re.IGNORECASE).strip(" -:()")
        out.append({"id": uuid.uuid4().hex, "name": (name or token).strip(), "level": int(level)})
    return out


def parse_cv_text_to_builder_payload(text: str) -> dict:
    base = default_builder_payload()
    key_values, sections = _parse_cv_lines(text)
    block_map = _block_map(base)

    personal_block = block_map.get("personal")
    if personal_block:
        personal_lines = [f"{k}: {v}" for k, v in key_values.items() if str(v).strip()]
        personal_block["items"] = personal_lines[:20]

    for title, lines in sections:
        section = _section_from_heading(title)
        block = block_map.get(section)
        if not block:
            block = {
                "id": uuid.uuid4().hex,
                "section": "custom",
                "title": title.strip() or "Custom",
                "kind": "list",
                "items": [],
            }
            base["blocks"].append(block)
            block_map = _block_map(base)

        block["title"] = title.strip() or block.get("title") or "Section"
        if block.get("kind") == "timeline":
            parsed = _parse_timeline(lines)
            if parsed:
                block["items"] = parsed
            continue
        if block.get("kind") == "personal":
            block["items"] = _parse_personal_items(lines)
            continue
        if block.get("kind") == "languages":
            block["items"] = _parse_languages(lines)
            continue
        if block.get("kind") == "paragraph":
            joined = " ".join(_strip_bullet(line) for line in lines if _strip_bullet(line))
            block["items"] = [joined] if joined else []
            continue
        if str(block.get("section") or "").strip().lower() == "skills":
            block["items"] = split_skill_items(lines)
        else:
            block["items"] = _split_items(lines)

    return base


def _latest_cv_doc(db, profile_id: int) -> Optional[CandidateDocument]:
    return (
        db.query(CandidateDocument)
        .filter(CandidateDocument.profile_id == profile_id, CandidateDocument.doc_type == "cv")
        .order_by(CandidateDocument.created_at.desc(), CandidateDocument.id.desc())
        .first()
    )


def resume_builder_source_doc(
    db,
    profile: Optional[CandidateProfile],
) -> Optional[CandidateDocument]:
    if not profile or not profile.id:
        return None
    source_doc_id = int(getattr(profile, "resume_builder_source_doc_id", 0) or 0)
    if source_doc_id > 0:
        row = (
            db.query(CandidateDocument)
            .filter(CandidateDocument.id == source_doc_id, CandidateDocument.profile_id == profile.id)
            .first()
        )
        if row:
            return row
    return _latest_cv_doc(db, profile.id)
