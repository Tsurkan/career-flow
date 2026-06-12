from __future__ import annotations

import re
from typing import Optional

from app.models import CandidateProfile
from app.services.resume_builder_core import (
    _canonical_personal_key,
    _clean_line,
    _copy_payload,
    _ensure_block,
    _language_level_display,
    _personal_lines,
    _unique_preserve,
    _upsert_personal_line,
    default_builder_payload,
)
from app.services.resume_builder_persistence import load_builder_payload


def builder_payload_to_text(payload: dict) -> str:
    lines: list[str] = []
    blocks = payload.get("blocks") if isinstance(payload, dict) else []
    if not isinstance(blocks, list):
        return ""

    for block in blocks:
        if not isinstance(block, dict):
            continue

        title = _clean_line(str(block.get("title") or ""))
        kind = str(block.get("kind") or "list")
        items = block.get("items") if isinstance(block.get("items"), list) else []

        if title:
            lines.append(f"{title}:")

        if kind == "personal":
            for raw in items:
                if isinstance(raw, dict):
                    label = _clean_line(str(raw.get("label") or ""))
                    value = _clean_line(str(raw.get("value") or ""))
                    if not value:
                        continue
                    lines.append(f"- {label}: {value}" if label else f"- {value}")
                    continue
                item = _clean_line(str(raw))
                if item:
                    lines.append(f"- {item}")

        elif kind == "list" and str(block.get("section") or "") == "courses":
            for raw in items:
                if isinstance(raw, dict):
                    line1 = _clean_line(str(raw.get("line1") or ""))
                    line2 = _clean_line(str(raw.get("line2") or ""))
                    if line1 and line2:
                        lines.append(f"- {line1} - {line2}")
                    elif line1:
                        lines.append(f"- {line1}")
                    elif line2:
                        lines.append(f"- {line2}")
                    continue
                item = _clean_line(str(raw))
                if item:
                    lines.append(f"- {item}")

        elif kind == "list":
            for raw in items:
                item = _clean_line(str(raw))
                if item:
                    lines.append(f"- {item}")

        elif kind == "paragraph":
            for raw in items:
                item = _clean_line(str(raw))
                if item:
                    lines.append(item)

        elif kind == "timeline":
            for row in items:
                if not isinstance(row, dict):
                    continue
                date = _clean_line(str(row.get("date") or ""))
                title_row = _clean_line(str(row.get("title") or ""))
                subtitle = _clean_line(str(row.get("subtitle") or ""))
                bullets = row.get("bullets") if isinstance(row.get("bullets"), list) else []
                if date:
                    lines.append(date)
                if title_row:
                    lines.append(title_row)
                if subtitle:
                    lines.append(subtitle)
                for raw_b in bullets:
                    bullet = _clean_line(str(raw_b))
                    if bullet:
                        lines.append(f"- {bullet}")

        elif kind == "languages":
            for row in items:
                if not isinstance(row, dict):
                    continue
                name = _clean_line(str(row.get("name") or ""))
                level_text = _language_level_display(row.get("level"))
                if not name:
                    continue
                if level_text:
                    lines.append(f"- {name} ({level_text})")
                else:
                    lines.append(f"- {name}")

        lines.append("")

    return "\n".join(lines).strip()


def _personal_pairs(items: list) -> tuple[list[dict[str, str]], str, str]:
    pairs: list[dict[str, str]] = []
    name = ""
    role = ""
    for raw in items:
        if isinstance(raw, dict):
            label_clean = _clean_line(str(raw.get("label") or ""))
            value_clean = _clean_line(str(raw.get("value") or ""))
            if not value_clean:
                continue
            pairs.append({"label": label_clean, "value": value_clean})
            key = _canonical_personal_key(label_clean)
            if key == "name" and not name:
                name = value_clean
            if key == "target_role" and not role:
                role = value_clean
            continue
        line = _clean_line(str(raw))
        if not line:
            continue
        if ":" in line:
            label, value = line.split(":", 1)
            label_clean = _clean_line(label)
            value_clean = _clean_line(value)
            if not label_clean or not value_clean:
                continue
            pairs.append({"label": label_clean, "value": value_clean})
            key = _canonical_personal_key(label_clean)
            if key == "name" and not name:
                name = value_clean
            if key == "target_role" and not role:
                role = value_clean
            continue
        pairs.append({"label": "", "value": line})
    return pairs, name, role


def _view_block(block: dict) -> dict:
    kind = str(block.get("kind") or "list")
    title = _clean_line(str(block.get("title") or "Section"))
    section = _clean_line(str(block.get("section") or "custom"))
    items = block.get("items") if isinstance(block.get("items"), list) else []
    out = {
        "section": section,
        "title": title or "Section",
        "kind": kind,
        "list_items": [],
        "course_items": [],
        "paragraph_text": "",
        "timeline_items": [],
        "language_items": [],
        "personal_items": [],
    }

    if kind == "paragraph":
        rows = [_clean_line(str(x)) for x in items if _clean_line(str(x))]
        out["paragraph_text"] = "\n".join(rows)
        return out

    if kind == "timeline":
        timeline_items: list[dict[str, object]] = []
        for row in items:
            if not isinstance(row, dict):
                continue
            bullets = [
                _clean_line(str(b))
                for b in (row.get("bullets") or [])
                if _clean_line(str(b))
            ]
            timeline_items.append(
                {
                    "date": _clean_line(str(row.get("date") or "")),
                    "title": _clean_line(str(row.get("title") or "")),
                    "subtitle": _clean_line(str(row.get("subtitle") or "")),
                    "bullets": bullets,
                }
            )
        out["timeline_items"] = [x for x in timeline_items if x.get("title") or x.get("date")]
        return out

    if kind == "languages":
        lang_items: list[dict[str, object]] = []
        for row in items:
            if not isinstance(row, dict):
                continue
            name = _clean_line(str(row.get("name") or ""))
            if not name:
                continue
            level_text = _language_level_display(row.get("level"))
            lang_items.append({"name": name, "level": level_text})
        out["language_items"] = lang_items
        return out

    if kind == "personal":
        pairs, _name, _role = _personal_pairs(items)
        out["personal_items"] = pairs
        return out

    if kind == "list" and section == "courses":
        rows: list[dict[str, str]] = []
        for raw in items:
            if isinstance(raw, dict):
                line1 = _clean_line(str(raw.get("line1") or ""))
                line2 = _clean_line(str(raw.get("line2") or ""))
            else:
                value = _clean_line(str(raw))
                line1 = value
                line2 = ""
                if " - " in value:
                    left, right = value.split(" - ", 1)
                    line1 = _clean_line(left)
                    line2 = _clean_line(right)
            if not line1 and not line2:
                continue
            rows.append({"line1": line1, "line2": line2})
        out["course_items"] = rows
        return out

    out["list_items"] = [_clean_line(str(x)) for x in items if _clean_line(str(x))]
    return out


def builder_payload_to_resume_model(payload: dict, profile: Optional[CandidateProfile] = None) -> dict:
    blocks = payload.get("blocks") if isinstance(payload, dict) else []
    if not isinstance(blocks, list):
        blocks = []

    normalized_blocks: list[dict] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        normalized_blocks.append(
            {
                "section": str(block.get("section") or "custom"),
                "title": str(block.get("title") or "Section"),
                "kind": str(block.get("kind") or "list"),
                "items": block.get("items") if isinstance(block.get("items"), list) else [],
            }
        )

    by_section: dict[str, list[dict]] = {}
    for block in normalized_blocks:
        key = str(block.get("section") or "custom")
        by_section.setdefault(key, []).append(block)

    sidebar_order = ("personal", "skills", "courses", "soft_skills", "hobbies", "languages")
    main_order = ("profile", "experience", "education")

    sidebar_blocks: list[dict] = []
    main_blocks: list[dict] = []

    name = ""
    role = ""

    for key in sidebar_order:
        for block in by_section.get(key, []):
            view = _view_block(block)
            sidebar_blocks.append(view)
            if view.get("kind") == "personal":
                pairs = view.get("personal_items") or []
                for pair in pairs:
                    if not isinstance(pair, dict):
                        continue
                    label = _clean_line(str(pair.get("label") or ""))
                    value = _clean_line(str(pair.get("value") or ""))
                    canonical = _canonical_personal_key(label)
                    if canonical == "name" and value and not name:
                        name = value
                    if canonical == "target_role" and value and not role:
                        role = value

    for key in main_order:
        for block in by_section.get(key, []):
            view = _view_block(block)
            main_blocks.append(view)
            if key == "profile" and view.get("paragraph_text") and not role:
                role = str(view.get("paragraph_text") or "").strip().split("\n", 1)[0][:90]

    custom_keys = [k for k in by_section.keys() if k not in set(sidebar_order + main_order)]
    for key in custom_keys:
        for block in by_section.get(key, []):
            main_blocks.append(_view_block(block))

    if not name:
        name = _clean_line(str(getattr(profile, "full_name", "") or "")) or "Candidate"
    if not role:
        role = "Backend Engineer"

    parts = [token for token in re.split(r"\s+", name) if token]
    if len(parts) >= 2:
        initials = (parts[0][:1] + parts[-1][:1]).upper()
    elif parts:
        initials = parts[0][:2].upper()
    else:
        initials = "CV"

    return {
        "name": name,
        "role": role,
        "initials": initials,
        "sidebar_blocks": sidebar_blocks,
        "main_blocks": main_blocks,
    }


def builder_payload_profile_facts(payload: dict) -> dict[str, str]:
    blocks = payload.get("blocks") if isinstance(payload, dict) else []
    if not isinstance(blocks, list):
        blocks = []

    facts = {
        "full_name": "",
        "email": "",
        "phone": "",
        "city": "",
        "country": "",
        "links_text": "",
        "summary_text": "",
        "languages_text": "",
        "target_roles_text": "",
        "skills_text": "",
    }
    links: list[str] = []
    skills: list[str] = []
    languages: list[str] = []

    for block in blocks:
        if not isinstance(block, dict):
            continue
        view = _view_block(block)
        section = str(view.get("section") or "").strip().lower()
        kind = str(view.get("kind") or "").strip().lower()

        if kind == "personal":
            for pair in view.get("personal_items") or []:
                if not isinstance(pair, dict):
                    continue
                label = _clean_line(str(pair.get("label") or ""))
                value = _clean_line(str(pair.get("value") or ""))
                if not value:
                    continue
                canonical = _canonical_personal_key(label)
                if canonical == "name" and not facts["full_name"]:
                    facts["full_name"] = value
                elif canonical == "email" and not facts["email"]:
                    facts["email"] = value
                elif canonical == "phone" and not facts["phone"]:
                    facts["phone"] = value
                elif canonical == "city" and not facts["city"]:
                    facts["city"] = value
                elif canonical == "country" and not facts["country"]:
                    facts["country"] = value
                elif canonical == "target_role" and not facts["target_roles_text"]:
                    facts["target_roles_text"] = value
                elif canonical in {"website", "linkedin"}:
                    links.append(value)
                elif "://" in value or "www." in value or "linkedin.com/" in value or "github.com/" in value:
                    links.append(value)

        elif section == "profile" and kind == "paragraph" and not facts["summary_text"]:
            facts["summary_text"] = str(view.get("paragraph_text") or "").strip()

        elif section == "languages" and kind == "languages":
            for row in view.get("language_items") or []:
                if not isinstance(row, dict):
                    continue
                name = _clean_line(str(row.get("name") or ""))
                level = _clean_line(str(row.get("level") or ""))
                if not name:
                    continue
                languages.append(f"{name} ({level})" if level else name)

        elif section == "skills":
            for item in view.get("list_items") or []:
                clean = _clean_line(str(item))
                if clean:
                    skills.append(clean)

    if not facts["target_roles_text"]:
        facts["target_roles_text"] = str(builder_payload_to_resume_model(payload).get("role") or "").strip()
    facts["links_text"] = ", ".join(_unique_preserve(links))
    facts["languages_text"] = ", ".join(_unique_preserve(languages))
    facts["skills_text"] = ", ".join(_unique_preserve(skills))
    return facts


def _profile_builder_shared_facts(profile: Optional[CandidateProfile]) -> dict[str, str]:
    if not profile:
        return {}
    return {
        "full_name": _clean_line(str(getattr(profile, "full_name", "") or "")),
        "email": _clean_line(str(getattr(profile, "email", "") or "")),
        "phone": _clean_line(str(getattr(profile, "phone", "") or "")),
        "city": _clean_line(str(getattr(profile, "city", "") or "")),
    }


def builder_payload_with_profile_facts(
    payload: dict | None,
    *,
    profile: Optional[CandidateProfile] = None,
    profile_facts: Optional[dict[str, str]] = None,
) -> dict:
    out = _copy_payload(payload)
    if not isinstance(out.get("blocks"), list):
        out = default_builder_payload()

    facts = profile_facts if isinstance(profile_facts, dict) else _profile_builder_shared_facts(profile)
    clean_facts = {key: _clean_line(value) for key, value in facts.items() if _clean_line(value)}
    if not clean_facts:
        return out

    personal_block = _ensure_block(out, section="personal", title="Persönliche Daten", kind="personal")
    personal_lines = _personal_lines(personal_block.get("items") or [])
    field_pairs = (
        ("Name", clean_facts.get("full_name", "")),
        ("E-Mail", clean_facts.get("email", "")),
        ("Telefon", clean_facts.get("phone", "")),
        ("Standort", clean_facts.get("city", "")),
    )
    for label, value in field_pairs:
        if value:
            personal_lines = _upsert_personal_line(personal_lines, label, value)
    personal_block["items"] = personal_lines
    return out


def load_resume_builder_text(db, profile: Optional[CandidateProfile]) -> str:
    if not profile or not profile.id:
        return ""
    payload = load_builder_payload(profile, db=db)
    if not payload:
        return ""
    return builder_payload_to_text(builder_payload_with_profile_facts(payload, profile=profile))
