from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Optional

from app.models import CandidateProfile
from app.services.llm_review_contract import resume_output_payload
from app.services.resume_builder import (
    builder_payload_profile_facts,
    builder_payload_to_resume_model,
    load_builder_payload,
)


SECTION_ORDER = (
    "headline",
    "personal_data",
    "summary",
    "skills",
    "experience",
    "current_development",
    "projects",
    "education",
    "languages",
    "soft_skills",
    "courses_certificates",
    "links",
)

SECTION_LABELS = {
    "headline": "Headline",
    "personal_data": "Personal Data",
    "summary": "Summary",
    "skills": "Skills",
    "experience": "Experience",
    "current_development": "Current Development",
    "projects": "Projects",
    "education": "Education",
    "languages": "Languages",
    "soft_skills": "Soft Skills",
    "courses_certificates": "Courses / Certificates",
    "links": "Links",
}


def _clean(value) -> str:
    return str(value or "").strip()


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", _clean(value).lower())


def _strip_mailto_markdown(value: str) -> str:
    return re.sub(
        r"\[([^\]]+)\]\(mailto:[^)]+\)",
        lambda match: (match.group(1) or "").strip(),
        _clean(value),
        flags=re.IGNORECASE,
    )


def _semantic_norm(value: str, *, strip_punct: bool = False) -> str:
    text = _strip_mailto_markdown(value).lower()
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")
    text = re.sub(r"\s+", " ", text)
    if strip_punct:
        text = re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE)
        text = re.sub(r"\s+", " ", text)
    return text.strip()


def _split_sentences(values) -> list[str]:
    out: list[str] = []
    for raw in values or []:
        text = _clean(raw)
        if not text:
            continue
        parts = re.split(r"(?<=[.!?])\s+|\n+", text)
        for part in parts:
            clean = _clean(part)
            if clean:
                out.append(clean)
    return _string_list(out)


def _personal_compare_value(value: str) -> str:
    text = _strip_mailto_markdown(value)
    if ":" in text:
        _label, tail = text.split(":", 1)
        text = tail
    email_match = re.search(r"[\w.\-+]+@[\w.\-]+\.\w+", text, flags=re.IGNORECASE)
    if email_match:
        return email_match.group(0).strip().lower()
    digits = re.sub(r"\D+", "", text)
    if len(digits) >= 6:
        return digits
    return _semantic_norm(text, strip_punct=True)


def _language_compare_value(value: str) -> str:
    text = _strip_mailto_markdown(value)
    if not text:
        return ""
    match = re.match(r"^\s*([A-Za-z\u00c0-\u024f]+(?:\s+[A-Za-z\u00c0-\u024f]+)*)", text)
    if match:
        return _semantic_norm(match.group(1))
    return _semantic_norm(text, strip_punct=True)


def _list_compare_key(section_key: str, value: str) -> str:
    key = str(section_key or "").strip().lower()
    if key == "personal_data":
        return _personal_compare_value(value)
    if key == "languages":
        return _language_compare_value(value)
    if key in {"courses_certificates", "education", "summary"}:
        return _semantic_norm(value, strip_punct=True)
    return _semantic_norm(value)


def _split_csv(text: str) -> list[str]:
    raw = _clean(text)
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for token in re.split(r"[,\n;]+", raw):
        clean = _clean(token)
        if not clean:
            continue
        key = _norm(clean)
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def _string_list(values) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        clean = _clean(raw)
        if not clean:
            continue
        key = _norm(clean)
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def _timeline_rows(rows) -> list[dict]:
    out: list[dict] = []
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue
        item = {
            "date": _clean(raw.get("date")),
            "title": _clean(raw.get("title")),
            "subtitle": _clean(raw.get("subtitle")),
            "bullets": _string_list(raw.get("bullets") or []),
        }
        if item["title"] or item["date"] or item["subtitle"] or item["bullets"]:
            out.append(item)
    return out


def _timeline_key(row: dict) -> str:
    return "|".join(
        [
            _norm(row.get("date") or ""),
            _norm(row.get("title") or ""),
            _norm(row.get("subtitle") or ""),
        ]
    )


def _best_timeline_match(target: dict, candidates: list[dict], used_indexes: set[int]) -> int:
    target_key = _timeline_key(target)
    if target_key:
        for idx, row in enumerate(candidates):
            if idx in used_indexes:
                continue
            if _timeline_key(row) == target_key:
                return idx

    best_idx = -1
    best_ratio = 0.0
    target_text = " ".join(
        [_clean(target.get("date")), _clean(target.get("title")), _clean(target.get("subtitle"))]
    ).strip()
    if not target_text:
        return -1
    for idx, row in enumerate(candidates):
        if idx in used_indexes:
            continue
        probe = " ".join([_clean(row.get("date")), _clean(row.get("title")), _clean(row.get("subtitle"))]).strip()
        if not probe:
            continue
        ratio = SequenceMatcher(
            None,
            _semantic_norm(target_text, strip_punct=True),
            _semantic_norm(probe, strip_punct=True),
        ).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_idx = idx
    if best_ratio >= 0.62:
        return best_idx
    target_title = _clean(target.get("title"))
    if target_title:
        best_idx = -1
        best_ratio = 0.0
        for idx, row in enumerate(candidates):
            if idx in used_indexes:
                continue
            probe_title = _clean(row.get("title"))
            if not probe_title:
                continue
            ratio = SequenceMatcher(
                None,
                _semantic_norm(target_title, strip_punct=True),
                _semantic_norm(probe_title, strip_punct=True),
            ).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_idx = idx
        if best_ratio >= 0.55:
            return best_idx
    return -1


def _best_list_match(
    *,
    section_key: str,
    target: str,
    candidates: list[str],
    used_indexes: set[int],
) -> int:
    target_key = _list_compare_key(section_key, target)
    if not target_key:
        return -1
    for idx, row in enumerate(candidates):
        if idx in used_indexes:
            continue
        if _list_compare_key(section_key, row) == target_key:
            return idx

    best_idx = -1
    best_ratio = 0.0
    for idx, row in enumerate(candidates):
        if idx in used_indexes:
            continue
        probe = _list_compare_key(section_key, row)
        if not probe:
            continue
        ratio = SequenceMatcher(None, target_key, probe).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_idx = idx
    lowered_key = str(section_key or "").strip().lower()
    if lowered_key.endswith("_bullets"):
        threshold = 0.7
    elif lowered_key in {"summary", "languages"}:
        threshold = 0.55
    else:
        threshold = 0.88
    if best_ratio >= threshold:
        return best_idx
    return -1


def _list_section_diff(*, key: str, old_items: list[str], new_items: list[str]) -> dict:
    used_old: set[int] = set()
    item_diffs: list[dict] = []
    added_items: list[str] = []
    changed_count = 0

    for new_item in new_items:
        match_idx = _best_list_match(
            section_key=key,
            target=new_item,
            candidates=old_items,
            used_indexes=used_old,
        )
        if match_idx < 0:
            item_diffs.append(
                {
                    "status": "added",
                    "new_text": new_item,
                    "old_text": "",
                }
            )
            added_items.append(new_item)
            changed_count += 1
            continue
        used_old.add(match_idx)
        old_item = old_items[match_idx]
        same_semantic = _list_compare_key(key, old_item) == _list_compare_key(key, new_item)
        item_status = "unchanged" if same_semantic else "rewritten"
        item_diffs.append(
            {
                "status": item_status,
                "new_text": new_item,
                "old_text": old_item,
            }
        )
        if item_status != "unchanged":
            changed_count += 1

    removed_items = [old_item for idx, old_item in enumerate(old_items) if idx not in used_old]
    changed_count += len(removed_items)

    if not old_items and new_items:
        status = "added"
    elif old_items and not new_items:
        status = "removed"
    elif changed_count == 0:
        status = "unchanged"
    else:
        status = "rewritten"

    return {
        "key": key,
        "label": SECTION_LABELS.get(key, key),
        "kind": "list",
        "status": status,
        "old_items": old_items,
        "new_items": new_items,
        "item_diffs": item_diffs,
        "added_items": added_items,
        "removed_items": removed_items,
        "changed_count": changed_count,
    }


def _scalar_section_diff(*, key: str, old_value: str, new_value: str) -> dict:
    old_clean = _clean(old_value)
    new_clean = _clean(new_value)
    if _norm(old_clean) == _norm(new_clean):
        status = "unchanged"
    elif not old_clean and new_clean:
        status = "added"
    elif old_clean and not new_clean:
        status = "removed"
    else:
        status = "rewritten"
    return {
        "key": key,
        "label": SECTION_LABELS.get(key, key),
        "kind": "scalar",
        "status": status,
        "old_value": old_clean,
        "new_value": new_clean,
        "changed_count": 0 if status == "unchanged" else 1,
    }


def _timeline_section_diff(*, key: str, old_rows: list[dict], new_rows: list[dict]) -> dict:
    used_old: set[int] = set()
    entry_diffs: list[dict] = []
    changed_count = 0

    for new_row in new_rows:
        match_idx = _best_timeline_match(new_row, old_rows, used_old)
        if match_idx < 0:
            entry_diffs.append(
                {
                    "status": "added",
                    "old_row": {},
                    "new_row": new_row,
                    "added_bullets": list(new_row.get("bullets") or []),
                    "removed_bullets": [],
                }
            )
            changed_count += max(1, len(new_row.get("bullets") or []))
            continue

        used_old.add(match_idx)
        old_row = old_rows[match_idx]
        bullets_diff = _list_section_diff(
            key=f"{key}_bullets",
            old_items=list(old_row.get("bullets") or []),
            new_items=list(new_row.get("bullets") or []),
        )
        field_changes = {
            field: _semantic_norm(old_row.get(field) or "", strip_punct=True)
            != _semantic_norm(new_row.get(field) or "", strip_punct=True)
            for field in ("date", "title", "subtitle")
        }
        header_changed = any(field_changes.values())
        status = "unchanged"
        if header_changed or bullets_diff["status"] != "unchanged":
            status = "rewritten"
            changed_count += max(1, bullets_diff["changed_count"] + (1 if header_changed else 0))
        entry_diffs.append(
            {
                "status": status,
                "old_row": old_row,
                "new_row": new_row,
                "field_changes": field_changes,
                "bullet_diffs": bullets_diff.get("item_diffs") or [],
                "added_bullets": bullets_diff["added_items"],
                "removed_bullets": bullets_diff["removed_items"],
            }
        )

    for idx, old_row in enumerate(old_rows):
        if idx in used_old:
            continue
        entry_diffs.append(
            {
                "status": "removed",
                "old_row": old_row,
                "new_row": {},
                "added_bullets": [],
                "removed_bullets": list(old_row.get("bullets") or []),
            }
        )
        changed_count += max(1, len(old_row.get("bullets") or []))

    if not old_rows and new_rows:
        status = "added"
    elif old_rows and not new_rows:
        status = "removed"
    elif changed_count == 0:
        status = "unchanged"
    else:
        status = "rewritten"

    return {
        "key": key,
        "label": SECTION_LABELS.get(key, key),
        "kind": "timeline",
        "status": status,
        "old_count": len(old_rows),
        "new_count": len(new_rows),
        "entries": entry_diffs,
        "changed_count": changed_count,
    }


def _builder_personal_lines(blocks: list[dict]) -> list[str]:
    lines: list[str] = []
    for block in blocks:
        if str(block.get("section") or "").strip().lower() != "personal":
            continue
        for row in block.get("personal_items") or []:
            if not isinstance(row, dict):
                continue
            label = _clean(row.get("label"))
            value = _clean(row.get("value"))
            if not value:
                continue
            lines.append(f"{label}: {value}" if label else value)
    return _string_list(lines)


def _builder_list_items(blocks: list[dict], *sections: str) -> list[str]:
    allowed = {section.strip().lower() for section in sections}
    out: list[str] = []
    for block in blocks:
        if str(block.get("section") or "").strip().lower() not in allowed:
            continue
        out.extend(_string_list(block.get("list_items") or []))
        for row in block.get("course_items") or []:
            if not isinstance(row, dict):
                continue
            line1 = _clean(row.get("line1"))
            line2 = _clean(row.get("line2"))
            if line1 or line2:
                out.append(line1 + (f" - {line2}" if line2 else ""))
    return _string_list(out)


def _builder_paragraph_items(blocks: list[dict], *sections: str) -> list[str]:
    allowed = {section.strip().lower() for section in sections}
    out: list[str] = []
    for block in blocks:
        if str(block.get("section") or "").strip().lower() not in allowed:
            continue
        text = _clean(block.get("paragraph_text"))
        if text:
            out.extend(_split_sentences(text.splitlines()))
    return _string_list(out)


def _builder_timeline_items(blocks: list[dict], *sections: str) -> list[dict]:
    allowed = {section.strip().lower() for section in sections}
    out: list[dict] = []
    for block in blocks:
        if str(block.get("section") or "").strip().lower() not in allowed:
            continue
        out.extend(_timeline_rows(block.get("timeline_items") or []))
    return out


def _baseline_resume_sections(db, profile: Optional[CandidateProfile]) -> dict:
    payload = load_builder_payload(profile, db=db) if profile else {}
    if not isinstance(payload, dict) or not payload:
        return {key: ([] if key != "headline" else "") for key in SECTION_ORDER}

    model = builder_payload_to_resume_model(payload, profile)
    builder_facts = builder_payload_profile_facts(payload)
    blocks = list(model.get("sidebar_blocks") or []) + list(model.get("main_blocks") or [])
    current_dev_sections = {"current_development", "currentdevelopment", "development", "integration"}
    project_sections = {"project", "projects"}

    languages: list[str] = []
    for block in blocks:
        if str(block.get("section") or "").strip().lower() != "languages":
            continue
        for row in block.get("language_items") or []:
            if not isinstance(row, dict):
                continue
            name = _clean(row.get("name"))
            level = _clean(row.get("level"))
            if name:
                languages.append(f"{name} {level}".strip() if level else name)

    return {
        "headline": _clean(model.get("role")),
        "personal_data": _builder_personal_lines(blocks),
        "summary": _builder_paragraph_items(blocks, "profile"),
        "skills": _builder_list_items(blocks, "skills"),
        "experience": _builder_timeline_items(blocks, "experience"),
        "current_development": _builder_timeline_items(blocks, *tuple(current_dev_sections)),
        "projects": _builder_timeline_items(blocks, *tuple(project_sections)),
        "education": _builder_timeline_items(blocks, "education"),
        "languages": _string_list(languages),
        "soft_skills": _builder_list_items(blocks, "soft_skills"),
        "courses_certificates": _builder_list_items(blocks, "courses", "certificates", "certificate"),
        "links": _split_csv(_clean(builder_facts.get("links_text"))),
    }


def _generated_resume_sections(normalized_payload: dict) -> dict:
    output = resume_output_payload(normalized_payload if isinstance(normalized_payload, dict) else {})
    return {
        "headline": _clean(output.get("headline")),
        "personal_data": _string_list(output.get("personal_data") or []),
        "summary": _split_sentences(output.get("summary") or []),
        "skills": _string_list(output.get("skills") or []),
        "experience": _timeline_rows(output.get("experience") or []),
        "current_development": _timeline_rows(output.get("current_development") or []),
        "projects": _timeline_rows(output.get("projects") or []),
        "education": _timeline_rows(output.get("education") or []),
        "languages": _string_list(output.get("languages") or []),
        "soft_skills": _string_list(output.get("soft_skills") or []),
        "courses_certificates": _string_list(output.get("courses_certificates") or []),
        "links": _string_list(output.get("links") or []),
    }


def build_resume_diff(
    *,
    db,
    profile: Optional[CandidateProfile],
    normalized_payload: dict,
) -> dict:
    baseline = _baseline_resume_sections(db, profile)
    generated = _generated_resume_sections(normalized_payload)
    sections: list[dict] = []

    for key in SECTION_ORDER:
        if key in {"experience", "current_development", "projects", "education"}:
            diff = _timeline_section_diff(key=key, old_rows=baseline.get(key) or [], new_rows=generated.get(key) or [])
        elif key == "headline":
            diff = _scalar_section_diff(key=key, old_value=baseline.get(key) or "", new_value=generated.get(key) or "")
        else:
            diff = _list_section_diff(key=key, old_items=baseline.get(key) or [], new_items=generated.get(key) or [])
        if diff.get("changed_count") or diff.get("status") != "unchanged" or baseline.get(key) or generated.get(key):
            sections.append(diff)

    return {
        "sections": sections,
        "has_changes": any(str(section.get("status") or "") != "unchanged" for section in sections),
        "changed_sections": sum(1 for section in sections if str(section.get("status") or "") != "unchanged"),
    }
