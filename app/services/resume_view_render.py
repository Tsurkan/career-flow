from __future__ import annotations

import html

from app.services.llm_review_render import normalize_personal_data_line
from app.services.resume_view_annotations import (
    RESUME_VIEW_SECTION_TITLES as _RESUME_VIEW_SECTION_TITLES,
    annotation_at as _annotation_at,
    build_builder_reference_lines_from_diff as _build_builder_reference_lines_from_diff,
    build_resume_line_annotations,
    line_change_state as _line_change_state,
    map_builder_annotations_from_reference as _map_builder_annotations_from_reference,
    normalize_resume_line,
    resume_diff_sections_by_key as _resume_diff_sections_by_key,
    timeline_header_text as _timeline_header_text,
)
from app.services.resume_diff import SECTION_ORDER as RESUME_DIFF_SECTION_ORDER


def _resume_view_tooltip(old_text: str) -> str:
    clean = str(old_text or "").strip()
    clean = normalize_personal_data_line(clean)
    label = f"\u0411\u044b\u043b\u043e: {clean}" if clean else "\u0411\u044b\u043b\u043e: \u2014"
    return html.escape(label, quote=True)


def _resume_view_line(text: str, *, changed: bool = False, old_text: str = "") -> str:
    escaped = html.escape(str(text or ""))
    if not changed:
        return escaped
    return (
        f'<span class="resume-inline-change" title="{_resume_view_tooltip(old_text)}">'
        f"{escaped}"
        "</span>"
    )


def _render_resume_list_lines(
    new_items: list[str],
    old_items: list[str],
    *,
    bullet: bool,
    normalizer=None,
    item_diffs: list[dict] | None = None,
) -> list[str]:
    lines: list[str] = []
    normalize = normalizer or (lambda value: str(value or "").strip())
    if item_diffs:
        for row in item_diffs:
            if not isinstance(row, dict):
                continue
            value = normalize(row.get("new_text"))
            if not value:
                continue
            current_line = f"- {value}" if bullet else value
            lines.append(
                _resume_view_line(
                    current_line,
                    changed=str(row.get("status") or "") != "unchanged",
                    old_text=str(row.get("old_text") or ""),
                )
            )
        return lines
    used_old_indexes: set[int] = set()
    baseline_lines = [(f"- {normalize(item)}" if bullet else normalize(item)) for item in old_items or [] if normalize(item)]
    for raw in new_items or []:
        value = normalize(raw)
        if not value:
            continue
        current_line = f"- {value}" if bullet else value
        changed, old_text = _line_change_state(current_line, baseline_lines, used_old_indexes)
        lines.append(_resume_view_line(current_line, changed=changed, old_text=old_text))
    return lines
def _render_resume_timeline_lines(entries: list[dict]) -> list[str]:
    lines: list[str] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        new_row = entry.get("new_row") if isinstance(entry.get("new_row"), dict) else {}
        old_row = entry.get("old_row") if isinstance(entry.get("old_row"), dict) else {}
        if not new_row:
            continue
        new_header = _timeline_header_text(new_row)
        old_header = _timeline_header_text(old_row)
        if new_header:
            field_changes = entry.get("field_changes") if isinstance(entry.get("field_changes"), dict) else {}
            header_changed = any(bool(value) for value in field_changes.values())
            if not header_changed and str(entry.get("status") or "") == "added":
                header_changed = True
            lines.append(_resume_view_line(new_header, changed=header_changed, old_text=old_header))
        bullet_diffs = entry.get("bullet_diffs") if isinstance(entry.get("bullet_diffs"), list) else []
        if bullet_diffs:
            for row in bullet_diffs:
                if not isinstance(row, dict):
                    continue
                bullet = str(row.get("new_text") or "").strip()
                if not bullet:
                    continue
                lines.append(
                    _resume_view_line(
                        f"- {bullet}",
                        changed=str(row.get("status") or "") != "unchanged",
                        old_text=str(row.get("old_text") or ""),
                    )
                )
        else:
            used_old_indexes: set[int] = set()
            baseline_lines = [f"- {str(item or '').strip()}" for item in list(old_row.get("bullets") or []) if str(item or "").strip()]
            for raw_bullet in list(new_row.get("bullets") or []):
                bullet = str(raw_bullet or "").strip()
                if not bullet:
                    continue
                current_line = f"- {bullet}"
                changed, old_text = _line_change_state(current_line, baseline_lines, used_old_indexes)
                if not changed and str(entry.get("status") or "") == "added":
                    changed = True
                lines.append(_resume_view_line(current_line, changed=changed, old_text=old_text))
        if new_header or list(new_row.get("bullets") or []):
            lines.append("")
    while lines and not str(lines[-1]).strip():
        lines.pop()
    return lines


def _render_resume_view_from_diff(resume_diff: dict) -> str:
    sections = _resume_diff_sections_by_key(resume_diff)
    if not sections:
        return ""
    lines: list[str] = []

    personal = sections.get("personal_data") or {}
    headline = sections.get("headline") or {}
    personal_lines: list[str] = []
    headline_value = str(headline.get("new_value") or "").strip()
    if headline_value:
        personal_lines.append(
            _resume_view_line(
                f"- Zielposition: {headline_value}",
                changed=str(headline.get("status") or "") != "unchanged",
                old_text=(f"- Zielposition: {str(headline.get('old_value') or '').strip()}" if str(headline.get("old_value") or "").strip() else ""),
            )
        )
    personal_lines.extend(
        _render_resume_list_lines(
            list(personal.get("new_items") or []),
            list(personal.get("old_items") or []),
            bullet=True,
            normalizer=normalize_personal_data_line,
            item_diffs=list(personal.get("item_diffs") or []),
        )
    )
    if personal_lines:
        lines.append(html.escape(_RESUME_VIEW_SECTION_TITLES["personal_data"]))
        lines.extend(personal_lines)

    for key in RESUME_DIFF_SECTION_ORDER:
        if key in {"headline", "personal_data"}:
            continue
        section = sections.get(key) or {}
        if not section:
            continue
        title = _RESUME_VIEW_SECTION_TITLES.get(key)
        if not title:
            continue
        block_lines: list[str] = [html.escape(title)]
        kind = str(section.get("kind") or "").strip()
        if kind == "timeline":
            block_lines.extend(_render_resume_timeline_lines(list(section.get("entries") or [])))
        elif key == "summary":
            block_lines.extend(
                _render_resume_list_lines(
                    list(section.get("new_items") or []),
                    list(section.get("old_items") or []),
                    bullet=False,
                    item_diffs=list(section.get("item_diffs") or []),
                )
            )
        else:
            block_lines.extend(
                _render_resume_list_lines(
                    list(section.get("new_items") or []),
                    list(section.get("old_items") or []),
                    bullet=True,
                    item_diffs=list(section.get("item_diffs") or []),
                )
            )
        if len(block_lines) > 1:
            if lines:
                lines.append("")
            lines.extend(block_lines)
    return "\n".join(lines).strip()


def render_resume_view_html(current_text: str, *, resume_diff: dict | None = None) -> str:
    rendered_from_diff = _render_resume_view_from_diff(resume_diff or {})
    if rendered_from_diff:
        return rendered_from_diff
    current = str(current_text or "")
    if not current:
        return ""
    return html.escape(current)


def _compose_resume_tooltip(*, builder_old_text: str = "", manual_old_text: str = "") -> str:
    parts: list[str] = []
    clean_builder = normalize_personal_data_line(str(builder_old_text or "").strip())
    clean_manual = normalize_personal_data_line(str(manual_old_text or "").strip())
    if clean_builder:
        parts.append(f"Resume Builder: {clean_builder}")
    if clean_manual:
        parts.append(f"\u041f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0435\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u0435: {clean_manual}")
    if not parts:
        parts.append("\u0411\u044b\u043b\u043e: \u2014")
    return html.escape(" | ".join(parts), quote=True)


def _render_resume_view_line(
    text: str,
    *,
    builder_changed: bool = False,
    builder_old_text: str = "",
    manual_changed: bool = False,
    manual_old_text: str = "",
) -> str:
    escaped = html.escape(str(text or ""))
    classes: list[str] = []
    if builder_changed:
        classes.append("resume-inline-change")
    if manual_changed:
        classes.append("resume-inline-manual-change")
    if not classes:
        return escaped
    tooltip = _compose_resume_tooltip(
        builder_old_text=builder_old_text,
        manual_old_text=manual_old_text,
    )
    return f'<span class="{" ".join(classes)}" title="{tooltip}">{escaped}</span>'




def _render_plain_resume_view_html(
    current_text: str,
    *,
    builder_annotations: list[dict] | None = None,
    manual_annotations: list[dict] | None = None,
) -> str:
    current_lines = str(current_text or "").splitlines()
    if not current_lines:
        return ""
    rendered: list[str] = []
    for idx, line in enumerate(current_lines):
        if not str(line or "").strip():
            rendered.append("")
            continue
        builder_row = _annotation_at(builder_annotations or [], idx)
        manual_row = _annotation_at(manual_annotations or [], idx)
        rendered.append(
            _render_resume_view_line(
                line,
                builder_changed=bool(builder_row.get("changed")),
                builder_old_text=str(builder_row.get("old_text") or ""),
                manual_changed=bool(manual_row.get("changed")),
                manual_old_text=str(manual_row.get("old_text") or ""),
            )
        )
    return "\n".join(rendered).strip()


def build_resume_view_state(
    current_text: str,
    *,
    previous_text: str = "",
    generated_text: str = "",
    resume_diff: dict | None = None,
    generated_resume_diff: dict | None = None,
) -> dict:
    current = str(current_text or "")
    previous = str(previous_text or "")
    generated = str(generated_text or "")
    active_resume_diff = resume_diff if isinstance(resume_diff, dict) else {}
    active_generated_diff = generated_resume_diff if isinstance(generated_resume_diff, dict) else {}

    manual_annotations_enabled = bool(
        current
        and previous
        and normalize_resume_line(current) != normalize_resume_line(previous)
        and (
            not generated
            or normalize_resume_line(current) != normalize_resume_line(generated)
        )
    )
    manual_annotations = (
        build_resume_line_annotations(current, previous)
        if manual_annotations_enabled
        else []
    )

    builder_reference_lines: list[dict] = []
    if active_resume_diff.get("sections") or []:
        builder_reference_lines = _build_builder_reference_lines_from_diff(active_resume_diff)
    elif generated and (active_generated_diff.get("sections") or []):
        builder_reference_lines = _build_builder_reference_lines_from_diff(active_generated_diff)

    builder_annotations = (
        _map_builder_annotations_from_reference(current, builder_reference_lines)
        if current and builder_reference_lines
        else []
    )

    view_html = _render_plain_resume_view_html(
        current,
        builder_annotations=builder_annotations,
        manual_annotations=manual_annotations,
    )
    if not view_html and current:
        view_html = html.escape(current)

    return {
        "html": view_html,
        "builder_annotations": builder_annotations,
        "manual_annotations": manual_annotations,
        "has_builder_highlights": any(bool(row.get("changed")) for row in builder_annotations),
        "has_manual_highlights": any(bool(row.get("changed")) for row in manual_annotations),
    }
