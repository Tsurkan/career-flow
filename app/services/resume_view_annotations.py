from __future__ import annotations

import difflib
import re

from app.services.llm_review_render import normalize_personal_data_line
from app.services.resume_diff import SECTION_ORDER as RESUME_DIFF_SECTION_ORDER


RESUME_VIEW_SECTION_TITLES = {
    "personal_data": "Persönliche Daten",
    "summary": "Persönliches Profil",
    "skills": "Fähigkeiten",
    "experience": "Meine Erfahrungen",
    "current_development": "Aktuelle Entwicklung in Deutschland",
    "projects": "Relevante Projekte",
    "education": "Bildung",
    "languages": "Sprachen",
    "soft_skills": "Soft Skills",
    "courses_certificates": "Kurse",
    "links": "Links",
}


def normalize_resume_line(line: str) -> str:
    clean = str(line or "").strip().lower()
    clean = re.sub(r"^\-\s*", "", clean)
    clean = re.sub(r"\s+", " ", clean)
    clean = re.sub(r"[^\w\s%/+-]+", "", clean, flags=re.UNICODE)
    return clean.strip()


def match_resume_line(current_line: str, baseline_lines: list[str], used_indexes: set[int]) -> tuple[int, str]:
    norm_current = normalize_resume_line(current_line)
    if not norm_current:
        return -1, ""
    best_ratio = 0.0
    best_text = ""
    best_idx = -1
    for idx, baseline_line in enumerate(baseline_lines):
        if idx in used_indexes:
            continue
        norm_baseline = normalize_resume_line(baseline_line)
        if not norm_baseline:
            continue
        if norm_baseline == norm_current:
            used_indexes.add(idx)
            return idx, ""
        ratio = difflib.SequenceMatcher(a=norm_baseline, b=norm_current).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_text = baseline_line
            best_idx = idx
    if best_idx >= 0 and best_ratio >= 0.58:
        used_indexes.add(best_idx)
        return best_idx, best_text
    return -1, ""


def resume_diff_sections_by_key(resume_diff: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in list((resume_diff or {}).get("sections") or []):
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "").strip()
        if key:
            out[key] = row
    return out


def line_change_state(current_line: str, baseline_lines: list[str], used_indexes: set[int]) -> tuple[bool, str]:
    normalized_current = normalize_resume_line(current_line)
    if not normalized_current:
        return False, ""
    baseline_norms = {normalize_resume_line(item) for item in baseline_lines if normalize_resume_line(item)}
    match_idx, old_match = match_resume_line(current_line, baseline_lines, used_indexes)
    if match_idx >= 0:
        return bool(old_match), old_match
    if normalized_current not in baseline_norms:
        return True, ""
    return False, ""


def timeline_header_text(row: dict) -> str:
    parts = [
        str((row or {}).get("date") or "").strip(),
        str((row or {}).get("title") or "").strip(),
        str((row or {}).get("subtitle") or "").strip(),
    ]
    return " | ".join([part for part in parts if part])


def build_resume_line_annotations(current_text: str, previous_text: str) -> list[dict]:
    current_lines = str(current_text or "").splitlines()
    previous_lines = str(previous_text or "").splitlines()
    if not current_lines:
        return []
    used_previous_indexes: set[int] = set()
    annotations: list[dict] = []
    for line in current_lines:
        if not str(line or "").strip():
            annotations.append({"changed": False, "old_text": ""})
            continue
        match_idx, old_text = match_resume_line(line, previous_lines, used_previous_indexes)
        if match_idx >= 0:
            annotations.append({"changed": bool(old_text), "old_text": old_text})
            continue
        norm_current = normalize_resume_line(line)
        if norm_current and any(normalize_resume_line(old_line) == norm_current for old_line in previous_lines):
            annotations.append({"changed": False, "old_text": ""})
            continue
        annotations.append({"changed": True, "old_text": ""})
    return annotations


def annotation_at(annotations: list[dict], index: int) -> dict:
    if index < 0 or index >= len(annotations):
        return {"changed": False, "old_text": ""}
    row = annotations[index]
    return row if isinstance(row, dict) else {"changed": False, "old_text": ""}


def resume_reference_line(text: str, *, changed: bool = False, old_text: str = "") -> dict:
    return {
        "text": str(text or ""),
        "changed": bool(changed),
        "old_text": str(old_text or ""),
    }


def build_reference_list_lines(
    new_items: list[str],
    *,
    bullet: bool,
    normalizer=None,
    item_diffs: list[dict] | None = None,
) -> list[dict]:
    lines: list[dict] = []
    normalize = normalizer or (lambda value: str(value or "").strip())
    for row in item_diffs or []:
        if not isinstance(row, dict):
            continue
        value = normalize(row.get("new_text"))
        if not value:
            continue
        current_line = f"- {value}" if bullet else value
        lines.append(
            resume_reference_line(
                current_line,
                changed=str(row.get("status") or "") != "unchanged",
                old_text=str(row.get("old_text") or ""),
            )
        )
    return lines


def build_reference_timeline_lines(entries: list[dict]) -> list[dict]:
    lines: list[dict] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        new_row = entry.get("new_row") if isinstance(entry.get("new_row"), dict) else {}
        old_row = entry.get("old_row") if isinstance(entry.get("old_row"), dict) else {}
        if not new_row:
            continue
        new_header = timeline_header_text(new_row)
        old_header = timeline_header_text(old_row)
        if new_header:
            field_changes = entry.get("field_changes") if isinstance(entry.get("field_changes"), dict) else {}
            header_changed = any(bool(value) for value in field_changes.values())
            if not header_changed and str(entry.get("status") or "") == "added":
                header_changed = True
            lines.append(
                resume_reference_line(
                    new_header,
                    changed=header_changed,
                    old_text=old_header,
                )
            )
        bullet_diffs = entry.get("bullet_diffs") if isinstance(entry.get("bullet_diffs"), list) else []
        for row in bullet_diffs:
            if not isinstance(row, dict):
                continue
            bullet = str(row.get("new_text") or "").strip()
            if not bullet:
                continue
            lines.append(
                resume_reference_line(
                    f"- {bullet}",
                    changed=str(row.get("status") or "") != "unchanged",
                    old_text=str(row.get("old_text") or ""),
                )
            )
        if not bullet_diffs:
            for raw_bullet in list(new_row.get("bullets") or []):
                bullet = str(raw_bullet or "").strip()
                if not bullet:
                    continue
                lines.append(
                    resume_reference_line(
                        f"- {bullet}",
                        changed=True,
                        old_text="",
                    )
                )
        if new_header or list(new_row.get("bullets") or []):
            lines.append(resume_reference_line(""))
    while lines and not str(lines[-1].get("text") or "").strip():
        lines.pop()
    return lines


def build_builder_reference_lines_from_diff(resume_diff: dict) -> list[dict]:
    sections = resume_diff_sections_by_key(resume_diff)
    if not sections:
        return []
    lines: list[dict] = []

    personal = sections.get("personal_data") or {}
    headline = sections.get("headline") or {}
    personal_lines: list[dict] = []
    headline_value = str(headline.get("new_value") or "").strip()
    if headline_value:
        personal_lines.append(
            resume_reference_line(
                f"- Zielposition: {headline_value}",
                changed=str(headline.get("status") or "") != "unchanged",
                old_text=(f"- Zielposition: {str(headline.get('old_value') or '').strip()}" if str(headline.get("old_value") or "").strip() else ""),
            )
        )
    personal_lines.extend(
        build_reference_list_lines(
            list(personal.get("new_items") or []),
            bullet=True,
            normalizer=normalize_personal_data_line,
            item_diffs=list(personal.get("item_diffs") or []),
        )
    )
    if personal_lines:
        lines.append(resume_reference_line(RESUME_VIEW_SECTION_TITLES["personal_data"]))
        lines.extend(personal_lines)

    for key in RESUME_DIFF_SECTION_ORDER:
        if key in {"headline", "personal_data"}:
            continue
        section = sections.get(key) or {}
        if not section:
            continue
        title = RESUME_VIEW_SECTION_TITLES.get(key)
        if not title:
            continue
        block_lines: list[dict] = [resume_reference_line(title)]
        kind = str(section.get("kind") or "").strip()
        if kind == "timeline":
            block_lines.extend(build_reference_timeline_lines(list(section.get("entries") or [])))
        elif key == "summary":
            block_lines.extend(
                build_reference_list_lines(
                    list(section.get("new_items") or []),
                    bullet=False,
                    item_diffs=list(section.get("item_diffs") or []),
                )
            )
        else:
            block_lines.extend(
                build_reference_list_lines(
                    list(section.get("new_items") or []),
                    bullet=True,
                    item_diffs=list(section.get("item_diffs") or []),
                )
            )
        if len(block_lines) > 1:
            if lines:
                lines.append(resume_reference_line(""))
            lines.extend(block_lines)
    return lines


def map_builder_annotations_from_reference(current_text: str, reference_lines: list[dict]) -> list[dict]:
    current_lines = str(current_text or "").splitlines()
    if not current_lines:
        return []
    reference_texts = [str((row or {}).get("text") or "") for row in reference_lines]
    used_indexes: set[int] = set()
    out: list[dict] = []
    for line in current_lines:
        if not str(line or "").strip():
            out.append({"changed": False, "old_text": ""})
            continue
        matched_idx, _old_text = match_resume_line(line, reference_texts, used_indexes)
        if matched_idx >= 0:
            ref_row = reference_lines[matched_idx]
            out.append(
                {
                    "changed": bool(ref_row.get("changed")),
                    "old_text": str(ref_row.get("old_text") or ""),
                }
            )
            continue
        out.append({"changed": False, "old_text": ""})
    return out
