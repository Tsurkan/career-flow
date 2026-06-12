from __future__ import annotations

import json
from json import JSONDecodeError
import re
import textwrap
from urllib.parse import urlparse

from app.services.resume_builder import builder_payload_to_resume_model
from app.services.text_normalization import normalize_for_match


RESUME_PDF_STYLE_REGISTRY: dict[str, dict[str, object]] = {
    "ats": {
        "label_key": "drafts.pdf_style.ats",
        "template_name": "resume_document_ats.html",
        "production_ready": True,
    }
}
# Expose only production-ready presentation themes over the shared export model.
SUPPORTED_RESUME_PDF_STYLES: tuple[str, ...] = tuple(
    key for key, item in RESUME_PDF_STYLE_REGISTRY.items() if bool(item.get("production_ready"))
)
DEFAULT_RESUME_PDF_STYLE = "ats"
RESUME_EXPORT_MODEL_REQUIRED_SECTIONS: tuple[str, ...] = ("profile", "skills")
RESUME_EXPORT_MODEL_TIMELINE_SECTIONS: tuple[str, ...] = (
    "experience",
    "projects",
    "current_development",
)


def resume_pdf_template_name(style: str | None) -> str:
    clean = normalize_resume_pdf_style(style)
    item = RESUME_PDF_STYLE_REGISTRY.get(clean) or {}
    return str(item.get("template_name") or "").strip()


def validate_resume_export_model_contract(model: dict) -> dict:
    """Validate the canonical resume render model consumed by all PDF themes."""
    if not isinstance(model, dict):
        return {
            "ok": False,
            "errors": ["model must be an object"],
            "warnings": [],
            "sections": [],
        }

    errors: list[str] = []
    warnings: list[str] = []
    role = str(model.get("role") or "").strip()
    contact_items = [str(item or "").strip() for item in (model.get("ats_contact_items") or []) if str(item or "").strip()]
    ordered_blocks = [block for block in (model.get("ordered_blocks") or []) if isinstance(block, dict)]
    sections = [str(block.get("section") or "").strip() for block in ordered_blocks if str(block.get("section") or "").strip()]
    section_set = set(sections)

    if not role:
        errors.append("role is required")
    if not contact_items:
        errors.append("ats_contact_items must contain at least one visible contact line")
    if not ordered_blocks:
        errors.append("ordered_blocks must contain at least one visible block")

    for section in RESUME_EXPORT_MODEL_REQUIRED_SECTIONS:
        if section not in section_set:
            errors.append(f"required section missing: {section}")
    if not any(section in section_set for section in RESUME_EXPORT_MODEL_TIMELINE_SECTIONS):
        errors.append("at least one timeline section is required")

    for index, block in enumerate(ordered_blocks):
        section = str(block.get("section") or "").strip()
        kind = str(block.get("kind") or "").strip()
        title = str(block.get("title") or "").strip()
        if not section:
            errors.append(f"block {index} is missing section")
        if not kind:
            errors.append(f"block {section or index} is missing kind")
        if not title:
            errors.append(f"block {section or index} is missing title")
        if kind == "paragraph" and not str(block.get("paragraph_text") or "").strip():
            errors.append(f"paragraph block is empty: {section or index}")
        elif kind == "timeline":
            rows = [
                row for row in (block.get("timeline_items") or [])
                if isinstance(row, dict)
                and (
                    str(row.get("title") or "").strip()
                    or str(row.get("date") or "").strip()
                    or [bullet for bullet in (row.get("bullets") or []) if str(bullet or "").strip()]
                )
            ]
            if not rows:
                errors.append(f"timeline block is empty: {section or index}")
        elif kind == "languages":
            rows = [
                row for row in (block.get("language_items") or [])
                if isinstance(row, dict) and str(row.get("name") or "").strip()
            ]
            if not rows:
                errors.append(f"languages block is empty: {section or index}")
        elif kind == "personal":
            rows = [
                row for row in (block.get("personal_items") or [])
                if isinstance(row, dict) and (str(row.get("label") or "").strip() or str(row.get("value") or "").strip())
            ]
            if not rows:
                errors.append(f"personal block is empty: {section or index}")
        elif kind not in {"paragraph", "timeline", "languages", "personal"}:
            list_items = [item for item in (block.get("list_items") or []) if str(item or "").strip()]
            course_items = [
                item for item in (block.get("course_items") or [])
                if isinstance(item, dict)
                and (str(item.get("line1") or "").strip() or str(item.get("line2") or "").strip())
            ]
            if not list_items and not course_items:
                errors.append(f"list block is empty: {section or index}")

    if len(sections) != len(set(sections)):
        warnings.append("duplicate section keys found")
    if len(contact_items) != len({item.lower() for item in contact_items}):
        warnings.append("duplicate contact lines found")

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "sections": sections,
    }


def _norm(value: str) -> str:
    return normalize_for_match(value)


def strip_resume_export_header_duplicates(text: str, *, title: str, subtitle: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""

    title_norm = _norm(title)
    subtitle_norm = _norm(subtitle)

    def _is_duplicate_personal_line(line: str) -> bool:
        clean = str(line or "").strip()
        if not clean:
            return False
        body = clean[1:].strip() if clean.startswith("-") else clean
        norm_body = _norm(body)
        if title_norm and norm_body == title_norm:
            return True
        if subtitle_norm and norm_body == subtitle_norm:
            return True
        for label_norm in (
            _norm("Name"),
            _norm("Zielposition"),
            _norm("Target Role"),
            _norm("Zielrolle"),
        ):
            prefix = f"{label_norm}:"
            if norm_body.startswith(prefix):
                value = body.split(":", 1)[1].strip()
                value_norm = _norm(value)
                if value_norm and value_norm in {title_norm, subtitle_norm}:
                    return True
        return False

    def _looks_like_heading(line: str) -> bool:
        clean = str(line or "").strip()
        if not clean:
            return False
        if clean.endswith(":") and len(clean) <= 64 and not clean.startswith("-"):
            return True
        if clean.isupper() and 3 <= len(clean) <= 40:
            return True
        return False

    cleaned_blocks: list[str] = []
    for block in re.split(r"\n\s*\n", raw):
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        kept: list[str] = []
        for line in lines:
            if _is_duplicate_personal_line(line):
                continue
            kept.append(line)
        if len(kept) == 1 and _looks_like_heading(kept[0]):
            continue
        if kept:
            cleaned_blocks.append("\n".join(kept))
    return "\n\n".join(cleaned_blocks).strip()


def extract_resume_text_role_line(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    for line in raw.splitlines():
        clean = str(line or "").strip()
        body = clean[1:].strip() if clean.startswith("-") else clean
        if ":" not in body:
            continue
        label, value = body.split(":", 1)
        label_norm = _norm(label)
        if label_norm in {
            _norm("Zielposition"),
            _norm("Target Role"),
            _norm("Zielrolle"),
        }:
            return value.strip()
    return ""


def split_resume_export_sections(text: str) -> list[tuple[str, list[str]]]:
    known_headings = {
        _norm("Persönliche Daten"),
        _norm("Persoenliche Daten"),
        _norm("Persönliches Profil"),
        _norm("Persoenliches Profil"),
        _norm("Profil"),
        _norm("Fähigkeiten"),
        _norm("Faehigkeiten"),
        _norm("Kenntnisse"),
        _norm("Meine Erfahrungen"),
        _norm("Berufserfahrung"),
        _norm("Aktuelle Entwicklung in Deutschland"),
        _norm("Relevante Projekte"),
        _norm("Projekte"),
        _norm("Bildung"),
        _norm("Sprachen"),
        _norm("Soft Skills"),
        _norm("Kurse"),
        _norm("Zertifikate und Kurse"),
        _norm("Links"),
    }
    blocks: list[tuple[str, list[str]]] = []
    for chunk in re.split(r"\n\s*\n", str(text or "").strip()):
        lines = [str(line or "").strip() for line in chunk.splitlines() if str(line or "").strip()]
        if not lines:
            continue
        heading = lines[0]
        heading_norm = _norm(heading)
        if heading_norm in known_headings:
            rows = lines[1:] if len(lines) > 1 else []
            blocks.append((heading, rows))
            continue
        if blocks:
            prev_heading, prev_rows = blocks[-1]
            blocks[-1] = (prev_heading, [*prev_rows, *lines])
            continue
        blocks.append((heading, lines[1:] if len(lines) > 1 else []))
    return blocks


def _template_language_items(rows: list[str]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for raw in rows:
        clean = str(raw or "").strip()
        if not clean:
            continue
        if " - " in clean:
            name, level = clean.split(" - ", 1)
        elif ":" in clean:
            name, level = clean.split(":", 1)
        else:
            parts = re.split(r"\s+(A1|A2|B1|B2|C1|C2)\b", clean, maxsplit=1, flags=re.IGNORECASE)
            if len(parts) >= 3:
                name = parts[0]
                level = parts[1]
            else:
                name = clean
                level = ""
        items.append({"name": str(name or "").strip(), "level": str(level or "").strip()})
    return [row for row in items if row.get("name")]


def _looks_like_date(text: str) -> bool:
    clean = str(text or "").strip()
    if not clean:
        return False
    return bool(
        re.search(r"\b\d{1,2}/\d{4}\b", clean)
        or re.search(r"\b\d{4}\b", clean)
        or re.search(r"\b(?:heute|present|aktuell)\b", clean, flags=re.IGNORECASE)
    )


def _timeline_items(rows: list[str]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    current: dict[str, object] | None = None

    def _push_current() -> None:
        nonlocal current
        if not current:
            return
        if current.get("date") or current.get("title") or current.get("subtitle") or current.get("bullets"):
            items.append(
                {
                    "date": str(current.get("date") or "").strip(),
                    "title": str(current.get("title") or "").strip(),
                    "subtitle": str(current.get("subtitle") or "").strip(),
                    "bullets": [str(x).strip() for x in (current.get("bullets") or []) if str(x).strip()],
                }
            )
        current = None

    for raw in rows:
        clean = str(raw or "").strip()
        if not clean:
            continue
        if clean.startswith("-"):
            bullet = clean.lstrip("- ").strip()
            if not bullet:
                continue
            if current is None:
                current = {"date": "", "title": "", "subtitle": "", "bullets": []}
            bullets = list(current.get("bullets") or [])
            bullets.append(bullet)
            current["bullets"] = bullets
            continue

        _push_current()
        parts = [part.strip() for part in clean.split(" | ") if part.strip()]
        if len(parts) >= 3:
            current = {
                "date": parts[0],
                "title": parts[1],
                "subtitle": " | ".join(parts[2:]),
                "bullets": [],
            }
            continue
        if len(parts) == 2:
            left, right = parts
            if _looks_like_date(left):
                current = {"date": left, "title": right, "subtitle": "", "bullets": []}
            else:
                current = {"date": "", "title": left, "subtitle": right, "bullets": []}
            continue
        current = {"date": "", "title": clean, "subtitle": "", "bullets": []}

    _push_current()
    return items


def _section_meta(heading: str, *, index: int) -> tuple[str, str]:
    heading_norm = _norm(heading)
    mapping = {
        _norm("Persönliche Daten"): ("personal", "personal"),
        _norm("Persoenliche Daten"): ("personal", "personal"),
        _norm("Persönliches Profil"): ("profile", "paragraph"),
        _norm("Persoenliches Profil"): ("profile", "paragraph"),
        _norm("Profil"): ("profile", "paragraph"),
        _norm("Fähigkeiten"): ("skills", "list"),
        _norm("Faehigkeiten"): ("skills", "list"),
        _norm("Kenntnisse"): ("skills", "list"),
        _norm("Meine Erfahrungen"): ("experience", "timeline"),
        _norm("Berufserfahrung"): ("experience", "timeline"),
        _norm("Aktuelle Entwicklung in Deutschland"): ("current_development", "timeline"),
        _norm("Relevante Projekte"): ("projects", "timeline"),
        _norm("Projekte"): ("projects", "timeline"),
        _norm("Bildung"): ("education", "timeline"),
        _norm("Sprachen"): ("languages", "languages"),
        _norm("Soft Skills"): ("soft_skills", "list"),
        _norm("Kurse"): ("courses", "list"),
        _norm("Zertifikate und Kurse"): ("courses", "list"),
        _norm("Links"): ("links", "list"),
    }
    section, kind = mapping.get(heading_norm, (f"custom_{index}", "list"))
    return section, kind


def _block_items(kind: str, rows: list[str]) -> list:
    clean_rows = [str(row or "").strip() for row in rows if str(row or "").strip()]
    if kind == "personal":
        return [row.lstrip("- ").strip() for row in clean_rows if row.lstrip("- ").strip()]
    if kind == "paragraph":
        return [row.lstrip("- ").strip() for row in clean_rows if row.lstrip("- ").strip()]
    if kind == "timeline":
        return _timeline_items(clean_rows)
    if kind == "languages":
        return _template_language_items([row.lstrip("- ").strip() for row in clean_rows])
    return [row.lstrip("- ").strip() for row in clean_rows if row.lstrip("- ").strip()]


def _builder_payload_from_resume_text(text: str) -> dict:
    blocks: list[dict] = []
    for index, (heading, rows) in enumerate(split_resume_export_sections(text)):
        section, kind = _section_meta(heading, index=index)
        items = _block_items(kind, rows)
        if not items:
            continue
        blocks.append(
            {
                "id": f"resume-export-{section}-{index}",
                "section": section,
                "title": _pdf_section_title(section, heading),
                "kind": kind,
                "items": items,
            }
        )
    return {"version": 1, "blocks": blocks}


def _personal_data_items_from_output(rows: list[str], *, role: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if role:
        items.append({"key": "target_role", "label": "Zielposition", "value": role})
    for raw in rows:
        clean = str(raw or "").strip().lstrip("- ").strip()
        if not clean:
            continue
        if ":" in clean:
            label, value = clean.split(":", 1)
            label = label.strip()
            value = value.strip()
            if value:
                items.append({"key": _canonical_personal_key(label), "label": label, "value": value})
            continue
        items.append({"key": "", "label": "", "value": clean})
    return items


def _language_items_from_output(rows: list[str]) -> list[dict[str, str]]:
    return _template_language_items([str(row or "").strip().lstrip("- ").strip() for row in rows])


def _timeline_items_from_output(rows: list[dict]) -> list[dict]:
    items: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        item = {
            "date": str(row.get("date") or "").strip(),
            "title": str(row.get("title") or "").strip(),
            "subtitle": str(row.get("subtitle") or "").strip(),
            "bullets": [str(item or "").strip() for item in (row.get("bullets") or []) if str(item or "").strip()],
        }
        if item["date"] or item["title"] or item["subtitle"] or item["bullets"]:
            items.append(item)
    return items


def _append_output_block(blocks: list[dict], *, section: str, title: str, kind: str, items: list) -> None:
    if not items:
        return
    blocks.append(
        {
            "id": f"resume-output-{section}",
            "section": section,
            "title": title,
            "kind": kind,
            "items": items,
        }
    )


def _builder_payload_from_resume_output(output: dict) -> dict:
    if not isinstance(output, dict):
        return {"version": 1, "blocks": []}
    role = str(output.get("headline") or "").strip()
    blocks: list[dict] = []
    _append_output_block(
        blocks,
        section="personal",
        title=_pdf_section_title("personal"),
        kind="personal",
        items=_personal_data_items_from_output(list(output.get("personal_data") or []), role=role),
    )
    _append_output_block(
        blocks,
        section="profile",
        title=_pdf_section_title("profile"),
        kind="paragraph",
        items=[str(item or "").strip() for item in (output.get("summary") or []) if str(item or "").strip()],
    )
    _append_output_block(
        blocks,
        section="skills",
        title=_pdf_section_title("skills"),
        kind="list",
        items=[str(item or "").strip() for item in (output.get("skills") or []) if str(item or "").strip()],
    )
    for section in (
        "experience",
        "current_development",
        "projects",
        "education",
    ):
        _append_output_block(
            blocks,
            section=section,
            title=_pdf_section_title(section),
            kind="timeline",
            items=_timeline_items_from_output(list(output.get(section) or [])),
        )
    _append_output_block(
        blocks,
        section="languages",
        title=_pdf_section_title("languages"),
        kind="languages",
        items=_language_items_from_output(list(output.get("languages") or [])),
    )
    _append_output_block(
        blocks,
        section="soft_skills",
        title=_pdf_section_title("soft_skills"),
        kind="list",
        items=[str(item or "").strip() for item in (output.get("soft_skills") or []) if str(item or "").strip()],
    )
    _append_output_block(
        blocks,
        section="courses",
        title=_pdf_section_title("courses"),
        kind="list",
        items=[
            str(item or "").strip()
            for item in (output.get("courses_certificates") or [])
            if str(item or "").strip()
        ],
    )
    _append_output_block(
        blocks,
        section="links",
        title="Links",
        kind="list",
        items=[str(item or "").strip() for item in (output.get("links") or []) if str(item or "").strip()],
    )
    return {"version": 1, "blocks": blocks}


def _canonical_personal_key(label: str) -> str:
    key = _norm(label)
    if not key:
        return ""
    if key in {"name"}:
        return "name"
    if key in {"zielposition", "target role", "zielrolle"}:
        return "target_role"
    if key in {"adresse", "anschrift", "address"}:
        return "address"
    if key in {"standort", "ort", "city", "wohnort"}:
        return "location"
    if "mail" in key:
        return "email"
    if "telefon" in key or "phone" in key or "mobil" in key:
        return "phone"
    if "linkedin" in key:
        return "linkedin"
    if "github" in key:
        return "github"
    if "website" in key or "portfolio" in key or "web" in key:
        return "website"
    return key


def normalize_resume_pdf_style(value: str | None) -> str:
    style = str(value or "").strip().lower()
    if not style:
        return DEFAULT_RESUME_PDF_STYLE
    if style not in SUPPORTED_RESUME_PDF_STYLES:
        raise ValueError(f"Unsupported resume PDF style: {style}")
    return style


PDF_SECTION_TITLES_DE: dict[str, str] = {
    "profile": "Profil",
    "experience": "Berufserfahrung",
    "current_development": "Aktuelle Entwicklung in Deutschland",
    "projects": "Projekte",
    "skills": "Kenntnisse",
    "education": "Bildung",
    "languages": "Sprachen",
    "courses": "Zertifikate und Kurse",
    "soft_skills": "Soft Skills",
    "links": "Links",
    "personal": "Persönliche Daten",
}


def _pdf_section_title(section: str, title_hint: str = "") -> str:
    clean = str(section or "").strip()
    return PDF_SECTION_TITLES_DE.get(clean) or str(title_hint or "").strip() or clean


def _move_links_to_sidebar(model: dict) -> None:
    sidebar_blocks = [dict(block) for block in (model.get("sidebar_blocks") or []) if isinstance(block, dict)]
    main_blocks = [dict(block) for block in (model.get("main_blocks") or []) if isinstance(block, dict)]
    moved = [block for block in main_blocks if str(block.get("section") or "") == "links"]
    if not moved:
        model["sidebar_blocks"] = sidebar_blocks
        model["main_blocks"] = main_blocks
        return
    model["main_blocks"] = [block for block in main_blocks if str(block.get("section") or "") != "links"]
    model["sidebar_blocks"] = [*sidebar_blocks, *moved]


def _ats_personal_split(model: dict) -> tuple[list[str], dict | None]:
    personal = next(
        (
            dict(block)
            for block in (model.get("sidebar_blocks") or [])
            if isinstance(block, dict) and str(block.get("section") or "") == "personal"
        ),
        None,
    )
    if not personal:
        return [], None

    contact_order = {
        "phone": 10,
        "email": 20,
        "address": 30,
        "location": 40,
        "linkedin": 50,
        "github": 60,
        "website": 70,
    }
    contact_rows: list[tuple[int, str]] = []
    remainder_rows: list[dict[str, str]] = []

    for row in personal.get("personal_items") or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "").strip()
        value = _plain_contact_text(str(row.get("value") or ""))
        if not value:
            continue
        canonical = _canonical_personal_key(label)
        if not canonical:
            low_value = _norm(value)
            if "@" in value:
                canonical = "email"
            elif any(token in low_value for token in ("linkedin.com", "github.com", "http", "www.")):
                canonical = "website"
            elif re.search(r"\+?\d[\d\s()/.-]{5,}", value):
                canonical = "phone"
        if canonical in {"name", "target_role"}:
            continue
        if canonical in contact_order:
            rendered = _plain_contact_text(f"{label}: {value}" if label else value)
            contact_rows.append((contact_order[canonical], rendered))
            continue
        remainder_rows.append({"label": label, "value": value})

    contact_items = [text for _order, text in sorted(contact_rows, key=lambda row: (row[0], row[1]))]
    if not remainder_rows:
        return contact_items, None
    return contact_items, {
        "section": "personal",
        "title": str(personal.get("title") or "Persoenliche Daten"),
        "kind": "personal",
        "personal_items": remainder_rows,
    }


def _ordered_blocks(model: dict, *, personal_block: dict | None = None) -> list[dict]:
    order = {
        "profile": 10,
        "personal": 15,
        "experience": 20,
        "projects": 30,
        "current_development": 40,
        "skills": 50,
        "education": 60,
        "languages": 70,
        "courses": 80,
        "soft_skills": 90,
        "links": 100,
    }
    merged: list[dict] = [
        *[dict(block) for block in (model.get("main_blocks") or []) if isinstance(block, dict)],
        *([dict(personal_block)] if isinstance(personal_block, dict) else []),
        *[
            dict(block)
            for block in (model.get("sidebar_blocks") or [])
            if isinstance(block, dict) and str(block.get("section") or "") != "personal"
        ],
    ]
    decorated: list[tuple[int, int, dict]] = []
    for index, block in enumerate(merged):
        section = str(block.get("section") or "")
        if section == "personal" and not block.get("personal_items"):
            continue
        if section == "personal" and not isinstance(personal_block, dict):
            continue
        decorated.append((order.get(section, 500), index, block))
    decorated.sort(key=lambda row: (row[0], row[1]))
    return [block for _sort, _index, block in decorated]


def _dedupe_contact_items(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        clean = str(raw or "").strip()
        key = _norm(clean)
        if not clean or key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def _plain_contact_text(value: str) -> str:
    clean = str(value or "").strip()
    if not clean:
        return ""

    def _replace_markdown_link(match: re.Match[str]) -> str:
        label = str(match.group(1) or "").strip()
        target = str(match.group(2) or "").strip()
        if target.lower().startswith("mailto:"):
            target = target[7:].split("?", 1)[0].strip()
        if "@" in target and ("@" not in label or label.lower().startswith("mailto:")):
            return target
        return label or target

    clean = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _replace_markdown_link, clean)
    clean = re.sub(r"\bmailto:([^\s|,;<>]+)", r"\1", clean, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", clean).strip()


def _safe_pdf_href(raw: str) -> str:
    value = str(raw or "").strip().rstrip(".,;)")
    if not value:
        return ""
    low = value.lower()
    if low.startswith(("http://", "https://")):
        try:
            parsed = urlparse(value)
        except ValueError:
            return ""
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return value
        return ""
    if low.startswith("mailto:"):
        address = value[7:].strip()
        if "@" in address and not any(ch.isspace() for ch in address):
            return f"mailto:{address}"
        return ""
    if low.startswith("tel:"):
        number = value[4:].strip()
        if re.search(r"\d", number):
            return "tel:" + re.sub(r"[^\d+]", "", number)
    return ""


def _pdf_link_segments(text: str) -> list[dict[str, str]]:
    raw = str(text or "")
    if not raw:
        return []
    segments: list[dict[str, str]] = []
    pos = 0
    markdown_pattern = re.compile(r"\[([^\]]{1,120})\]\((https?://[^)\s]+|mailto:[^)\s]+|tel:[^)\s]+)\)")
    raw_url_pattern = re.compile(r"(?<!\()(?P<url>https?://[^\s<>)]+)")
    for match in markdown_pattern.finditer(raw):
        if match.start() > pos:
            segments.extend(_pdf_link_segments(raw[pos : match.start()]))
        label = str(match.group(1) or "").strip()
        href = _safe_pdf_href(str(match.group(2) or ""))
        if label and href:
            segments.append({"text": label, "href": href})
        else:
            segments.append({"text": match.group(0), "href": ""})
        pos = match.end()
    tail = raw[pos:]
    last = 0
    for match in raw_url_pattern.finditer(tail):
        if match.start() > last:
            segments.append({"text": tail[last : match.start()], "href": ""})
        url_text = str(match.group("url") or "")
        href = _safe_pdf_href(url_text)
        segments.append({"text": url_text, "href": href})
        last = match.end()
    if last < len(tail):
        segments.append({"text": tail[last:], "href": ""})
    return [segment for segment in segments if str(segment.get("text") or "")]


def _line_segments(text: str) -> list[dict[str, str]]:
    return _pdf_link_segments(str(text or ""))


def _single_markdown_link_label(text: str) -> str:
    clean = str(text or "").strip()
    match = re.fullmatch(r"\[([^\]]{1,120})\]\((https?://[^)\s]+|mailto:[^)\s]+|tel:[^)\s]+)\)", clean)
    if not match:
        return ""
    return str(match.group(1) or "").strip()


def _project_title_with_inline_proof(row: dict) -> dict:
    title = str(row.get("title") or "").strip()
    if not title or _pdf_link_segments(title) != [{"text": title, "href": ""}]:
        return row
    bullets = [str(bullet or "").strip() for bullet in (row.get("bullets") or []) if str(bullet or "").strip()]
    proof_index = -1
    proof_link = ""
    for index, bullet in enumerate(bullets):
        match = re.fullmatch(
            r"(?i)\s*(?:projektlink|project link|link|proof|nachweis)\s*:\s*(\[([^\]]{1,120})\]\((https?://[^)\s]+)\)|https?://[^\s<>)]+)\s*",
            bullet,
        )
        if not match:
            continue
        candidate = str(match.group(1) or "").strip()
        if candidate.startswith("http"):
            candidate = f"[GitHub]({candidate})" if "github.com" in candidate.lower() else f"[Demo]({candidate})"
        if _safe_pdf_href(re.sub(r"^.*\((.+)\)$", r"\1", candidate)):
            proof_index = index
            proof_link = candidate
            break
    if proof_index < 0 or not proof_link:
        return row
    next_row = dict(row)
    next_row["title"] = f"{title}: {proof_link}"
    proof_label = _single_markdown_link_label(proof_link)
    subtitle = str(next_row.get("subtitle") or "").strip()
    if proof_label and subtitle.casefold() == proof_label.casefold():
        next_row["subtitle"] = ""
    next_row["bullets"] = [bullet for index, bullet in enumerate(bullets) if index != proof_index]
    return next_row


def _wrapped_line_count(text: str, *, width: int) -> int:
    clean = str(text or "").strip()
    if not clean:
        return 0
    total = 0
    for part in re.split(r"\n+", clean):
        row = str(part or "").strip()
        if not row:
            continue
        total += max(
            1,
            len(
                textwrap.wrap(
                    row,
                    width=max(24, int(width or 1)),
                    break_long_words=False,
                    break_on_hyphens=False,
                )
            ),
        )
    return total


def _ats_duplicate_line_count(model: dict) -> int:
    seen: set[str] = set()
    duplicates = 0
    lines: list[str] = [str(item or "").strip() for item in (model.get("ats_contact_items") or [])]
    for block in model.get("ordered_blocks") or []:
        if not isinstance(block, dict):
            continue
        kind = str(block.get("kind") or "").strip()
        if kind == "paragraph":
            lines.extend([str(block.get("paragraph_text") or "").strip()])
        elif kind == "timeline":
            for item in block.get("timeline_items") or []:
                if not isinstance(item, dict):
                    continue
                lines.append(
                    " | ".join(
                        [
                            str(part or "").strip()
                            for part in (item.get("date"), item.get("title"), item.get("subtitle"))
                            if str(part or "").strip()
                        ]
                    )
                )
                lines.extend([str(bullet or "").strip() for bullet in (item.get("bullets") or [])])
        elif kind == "languages":
            for row in block.get("language_items") or []:
                if not isinstance(row, dict):
                    continue
                label = str(row.get("name") or "").strip()
                level = str(row.get("level") or "").strip()
                lines.append(f"{label} ({level})" if label and level else label)
        elif kind == "personal":
            for row in block.get("personal_items") or []:
                if not isinstance(row, dict):
                    continue
                label = str(row.get("label") or "").strip()
                value = str(row.get("value") or "").strip()
                lines.append(f"{label}: {value}" if value and label else value)
        else:
            lines.extend([str(item or "").strip() for item in (block.get("list_items") or [])])
    for raw in lines:
        key = _norm(raw)
        if not key:
            continue
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
    return duplicates


def _ats_estimated_lines(model: dict) -> int:
    lines = 3
    contacts = " | ".join([str(item or "").strip() for item in (model.get("ats_contact_items") or []) if str(item or "").strip()])
    if contacts:
        lines += _wrapped_line_count(contacts, width=88)
    for block in model.get("ordered_blocks") or []:
        if not isinstance(block, dict):
            continue
        kind = str(block.get("kind") or "").strip()
        lines += 2
        if kind == "paragraph":
            lines += _wrapped_line_count(str(block.get("paragraph_text") or ""), width=92)
        elif kind == "timeline":
            for item in block.get("timeline_items") or []:
                if not isinstance(item, dict):
                    continue
                header = " | ".join(
                    [
                        str(part or "").strip()
                        for part in (item.get("date"), item.get("title"), item.get("subtitle"))
                        if str(part or "").strip()
                    ]
                )
                lines += max(1, _wrapped_line_count(header, width=92))
                subtitle = str(item.get("subtitle") or "").strip()
                if subtitle:
                    lines += _wrapped_line_count(subtitle, width=96) - _wrapped_line_count(subtitle, width=92)
                for bullet in item.get("bullets") or []:
                    lines += max(1, _wrapped_line_count(str(bullet or ""), width=88))
                lines += 1
        elif kind == "languages":
            for row in block.get("language_items") or []:
                if not isinstance(row, dict):
                    continue
                label = str(row.get("name") or "").strip()
                level = str(row.get("level") or "").strip()
                lines += max(1, _wrapped_line_count(f"{label} ({level})" if label and level else label, width=88))
        elif kind == "personal":
            for row in block.get("personal_items") or []:
                if not isinstance(row, dict):
                    continue
                label = str(row.get("label") or "").strip()
                value = str(row.get("value") or "").strip()
                lines += max(1, _wrapped_line_count(f"{label}: {value}" if label and value else value, width=88))
        else:
            for item in block.get("list_items") or []:
                lines += max(1, _wrapped_line_count(str(item or ""), width=88))
    return max(0, lines)


def _resume_layout_risk_counts(model: dict) -> dict:
    ordered_blocks = [dict(block) for block in (model.get("ordered_blocks") or []) if isinstance(block, dict)]
    long_bullets = 0
    long_paragraphs = 0
    orphan_headings = 0
    empty_blocks = 0
    for block in ordered_blocks:
        kind = str(block.get("kind") or "").strip()
        section = str(block.get("section") or "").strip()
        has_content = False
        if kind == "paragraph":
            text = str(block.get("paragraph_text") or "").strip()
            has_content = bool(text)
            if _wrapped_line_count(text, width=92) > 6:
                long_paragraphs += 1
        elif kind == "timeline":
            for item in block.get("timeline_items") or []:
                if not isinstance(item, dict):
                    continue
                item_has_content = bool(
                    str(item.get("date") or "").strip()
                    or str(item.get("title") or "").strip()
                    or str(item.get("subtitle") or "").strip()
                    or [bullet for bullet in (item.get("bullets") or []) if str(bullet or "").strip()]
                )
                has_content = has_content or item_has_content
                for bullet in item.get("bullets") or []:
                    if _wrapped_line_count(str(bullet or ""), width=88) > 3:
                        long_bullets += 1
        elif kind == "languages":
            has_content = any(
                isinstance(row, dict) and str(row.get("name") or "").strip()
                for row in (block.get("language_items") or [])
            )
        elif kind == "personal":
            has_content = any(
                isinstance(row, dict)
                and (str(row.get("label") or "").strip() or str(row.get("value") or "").strip())
                for row in (block.get("personal_items") or [])
            )
        else:
            has_content = any(str(item or "").strip() for item in (block.get("list_items") or [])) or any(
                isinstance(item, dict)
                and (str(item.get("line1") or "").strip() or str(item.get("line2") or "").strip())
                for item in (block.get("course_items") or [])
            )
        if not has_content:
            empty_blocks += 1
            if section:
                orphan_headings += 1
    return {
        "long_bullet_count": long_bullets,
        "long_paragraph_count": long_paragraphs,
        "empty_block_count": empty_blocks,
        "orphan_heading_count": orphan_headings,
    }


def validate_resume_theme_layout(model: dict, *, max_pages: int = 2) -> dict:
    contract = validate_resume_export_model_contract(model)
    lines_estimate = _ats_estimated_lines(model)
    pages_estimate = max(1, (lines_estimate + 51) // 52) if lines_estimate else 0
    counts = _resume_layout_risk_counts(model if isinstance(model, dict) else {})
    risks: list[str] = []
    if int(max_pages or 0) > 0 and pages_estimate > int(max_pages):
        risks.append("estimated_page_overflow")
    if counts["orphan_heading_count"]:
        risks.append("orphan_headings")
    if counts["empty_block_count"]:
        risks.append("empty_blocks")
    if counts["long_bullet_count"]:
        risks.append("long_bullets")
    if counts["long_paragraph_count"]:
        risks.append("long_paragraphs")
    return {
        "ok": bool(contract.get("ok")) and not risks,
        "contract_ok": bool(contract.get("ok")),
        "contract_errors": list(contract.get("errors") or []),
        "contract_warnings": list(contract.get("warnings") or []),
        "risks": risks,
        "estimated_lines": lines_estimate,
        "estimated_pages": pages_estimate,
        "max_pages": int(max_pages or 0),
        **counts,
    }


def build_ats_preflight_report(model: dict) -> dict:
    ordered_blocks = [dict(block) for block in (model.get("ordered_blocks") or []) if isinstance(block, dict)]
    contact_items = [str(item or "").strip() for item in (model.get("ats_contact_items") or []) if str(item or "").strip()]
    section_map = {
        str(block.get("section") or "").strip(): block
        for block in ordered_blocks
        if str(block.get("section") or "").strip()
    }
    lines_estimate = _ats_estimated_lines(model)
    pages_estimate = max(1, (lines_estimate + 51) // 52) if ordered_blocks or contact_items else 0
    primary_missing: list[str] = []
    if not str(model.get("role") or "").strip():
        primary_missing.append("role")
    if not contact_items:
        primary_missing.append("contacts")
    if not (section_map.get("experience") or {}).get("timeline_items") and not (section_map.get("projects") or {}).get("timeline_items"):
        primary_missing.append("experience")
    if not (section_map.get("skills") or {}).get("list_items"):
        primary_missing.append("skills")
    if not str((section_map.get("profile") or {}).get("paragraph_text") or "").strip():
        primary_missing.append("profile")

    layout = validate_resume_theme_layout(model, max_pages=2)
    long_bullets = int(layout.get("long_bullet_count") or 0)
    long_paragraphs = int(layout.get("long_paragraph_count") or 0)

    duplicate_line_count = _ats_duplicate_line_count(model)
    warnings: list[str] = []
    blocks: list[str] = []

    if not ordered_blocks:
        blocks.append("ATS export model is empty. Resume needs at least one visible section.")
    if "estimated_page_overflow" in (layout.get("risks") or []):
        warnings.append(f"ATS layout may exceed 2 pages ({pages_estimate} pages estimated).")
    if "role" in primary_missing:
        warnings.append("ATS header is missing a target role line.")
    if "contacts" in primary_missing:
        warnings.append("ATS header has no contact line after normalization.")
    if "experience" in primary_missing:
        warnings.append("ATS resume has no experience or project timeline section.")
    if "skills" in primary_missing:
        warnings.append("ATS resume has no skills section.")
    if "profile" in primary_missing:
        warnings.append("ATS resume has no short profile/summary section.")
    if long_bullets:
        warnings.append(f"ATS resume has {long_bullets} bullet(s) that look too long.")
    if long_paragraphs:
        warnings.append(f"ATS resume has {long_paragraphs} paragraph section(s) that look too dense.")
    if duplicate_line_count:
        warnings.append(f"ATS resume repeats {duplicate_line_count} line(s) after normalization.")

    return {
        "ats_ready": len(blocks) == 0,
        "ats_blocks": blocks,
        "ats_warnings": warnings,
        "ats_estimated_lines": lines_estimate,
        "ats_estimated_pages": pages_estimate,
        "ats_overflow": pages_estimate > 2,
        "ats_has_role": bool(str(model.get("role") or "").strip()),
        "ats_contact_items_count": len(contact_items),
        "ats_primary_sections_missing": primary_missing,
        "ats_long_bullet_count": long_bullets,
        "ats_long_paragraph_count": long_paragraphs,
        "ats_duplicate_line_count": duplicate_line_count,
    }


def build_resume_export_model(*, text: str, profile, role_hint: str = "") -> dict:
    payload = _builder_payload_from_resume_text(text)
    model = builder_payload_to_resume_model(payload, profile=profile)
    _move_links_to_sidebar(model)

    role = extract_resume_text_role_line(text).strip()
    if not role:
        role = str(role_hint or "").strip()
    if not role:
        current = str(model.get("role") or "").strip()
        if current and current != "Backend Engineer":
            role = current
    if role:
        model["role"] = role

    contact_items, personal_block = _ats_personal_split(model)
    model["ordered_blocks"] = _ordered_blocks(model, personal_block=personal_block)
    model["ats_contact_items"] = _dedupe_contact_items(contact_items)
    return model


def build_resume_export_model_from_output(*, output: dict, profile, role_hint: str = "") -> dict:
    payload = _builder_payload_from_resume_output(output)
    model = builder_payload_to_resume_model(payload, profile=profile)
    _move_links_to_sidebar(model)

    role = str((output or {}).get("headline") or "").strip() if isinstance(output, dict) else ""
    if not role:
        role = str(role_hint or "").strip()
    if role:
        model["role"] = role

    contact_items, personal_block = _ats_personal_split(model)
    model["ordered_blocks"] = _ordered_blocks(model, personal_block=personal_block)
    model["ats_contact_items"] = _dedupe_contact_items(contact_items)
    return model


def _profile_builder_static_language_items(profile) -> list[dict[str, str]]:
    raw = str(getattr(profile, "resume_builder_payload_json", "") or "").strip()
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    try:
        model = builder_payload_to_resume_model(payload, profile=profile)
    except Exception:
        return []
    for block in model.get("sidebar_blocks") or []:
        if not isinstance(block, dict):
            continue
        if str(block.get("section") or "").strip() != "languages":
            continue
        items: list[dict[str, str]] = []
        for row in block.get("language_items") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            level = str(row.get("level") or "").strip()
            if not name:
                continue
            items.append({"name": name, "level": level})
        if items:
            return items
    return []


def _prepare_ats_contact_items(items: list[str]) -> list[str]:
    prepared_by_key: dict[str, str] = {}
    label_by_key = {
        "phone": "Telefon",
        "email": "E-Mail",
        "location": "Standort",
    }
    for raw in items:
        clean = _plain_contact_text(str(raw or ""))
        if not clean:
            continue
        label, value = (clean.split(":", 1) if ":" in clean else ("", clean))
        label = label.strip()
        value = value.strip()
        canonical = _canonical_personal_key(label)
        if canonical not in {"phone", "email", "location"}:
            continue
        if not value:
            continue
        prepared_by_key.setdefault(canonical, f"{label_by_key[canonical]}: {value}")
    return [prepared_by_key[key] for key in ("phone", "email", "location") if key in prepared_by_key]


def _compact_skill_list(items: list[str]) -> list[str]:
    compact: list[str] = []
    seen: set[str] = set()
    for raw in items:
        clean = str(raw or "").strip()
        if not clean:
            continue
        normalized = re.sub(r"\s*\([^)]*\)\s*$", "", clean).strip()
        key = _norm(normalized)
        if not key or key in seen:
            continue
        seen.add(key)
        compact.append(normalized)
    return compact


def _group_ats_language_items(items: list[dict[str, str]]) -> list[dict[str, str]]:
    grouped: list[dict[str, str]] = []
    index_by_level: dict[str, int] = {}
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        level = str(raw.get("level") or "").strip()
        if not name:
            continue
        if not level:
            grouped.append({"name": name, "level": ""})
            continue
        key = _norm(level)
        if key in index_by_level:
            target = grouped[index_by_level[key]]
            existing_names = [part.strip() for part in str(target.get("name") or "").split(",") if part.strip()]
            if _norm(name) not in {_norm(part) for part in existing_names}:
                target["name"] = f"{target.get('name')}, {name}"
            continue
        index_by_level[key] = len(grouped)
        grouped.append({"name": name, "level": level})
    return grouped


def _prepare_ats_blocks(blocks: list[dict], *, static_languages: list[dict[str, str]] | None = None) -> list[dict]:
    prepared_blocks: list[dict] = []
    has_languages = False
    for raw_block in blocks:
        if not isinstance(raw_block, dict):
            continue
        block = dict(raw_block)
        section = str(block.get("section") or "").strip()
        block["title"] = _pdf_section_title(section, str(block.get("title") or ""))
        if section == "personal":
            continue
        if section in {"skills", "soft_skills"}:
            compact_skills = _compact_skill_list(block.get("list_items") or [])
            if compact_skills:
                block["kind"] = "paragraph"
                block["paragraph_text"] = " | ".join(compact_skills)
                block["list_items"] = compact_skills
                block["paragraph_segments"] = _line_segments(block["paragraph_text"])
        if section == "languages":
            has_languages = True
            if static_languages:
                block["kind"] = "languages"
                block["language_items"] = _group_ats_language_items([dict(item) for item in static_languages])
            else:
                block["language_items"] = _group_ats_language_items(
                    [dict(item) for item in (block.get("language_items") or []) if isinstance(item, dict)]
                )
        if section == "education":
            block["timeline_items"] = _filter_ats_education_items(block.get("timeline_items") or [])
        if str(block.get("kind") or "").strip() == "paragraph":
            block["paragraph_segments"] = _line_segments(str(block.get("paragraph_text") or ""))
        if str(block.get("kind") or "").strip() == "timeline":
            timeline_items: list[dict] = []
            for item in block.get("timeline_items") or []:
                if not isinstance(item, dict):
                    continue
                row = dict(item)
                if section == "projects":
                    row = _project_title_with_inline_proof(row)
                row["title_segments"] = _line_segments(str(row.get("title") or ""))
                row["subtitle_segments"] = _line_segments(str(row.get("subtitle") or ""))
                row["bullet_items"] = [
                    {"segments": _line_segments(str(bullet or ""))}
                    for bullet in (row.get("bullets") or [])
                    if str(bullet or "").strip()
                ]
                timeline_items.append(row)
            block["timeline_items"] = timeline_items
        if str(block.get("kind") or "").strip() not in {"paragraph", "timeline", "languages"}:
            block["list_item_segments"] = [
                _line_segments(str(item or ""))
                for item in (block.get("list_items") or [])
                if str(item or "").strip()
            ]
        if section == "courses":
            block["course_items"] = [
                {
                    **dict(item),
                    "segments": _line_segments(
                        (
                            str(item.get("line1") or "").strip()
                            + (f": {str(item.get('line2') or '').strip()}" if str(item.get("line2") or "").strip() else "")
                        )
                    ),
                }
                for item in (block.get("course_items") or [])
                if isinstance(item, dict)
            ]
        kind = str(block.get("kind") or "").strip()
        if kind == "paragraph" and not str(block.get("paragraph_text") or "").strip():
            continue
        if kind == "timeline" and not [row for row in (block.get("timeline_items") or []) if isinstance(row, dict) and (str(row.get("title") or "").strip() or str(row.get("date") or "").strip())]:
            continue
        if kind == "languages" and not [row for row in (block.get("language_items") or []) if isinstance(row, dict) and str(row.get("name") or "").strip()]:
            continue
        if (
            kind not in {"paragraph", "timeline", "languages"}
            and not [item for item in (block.get("list_items") or []) if str(item or "").strip()]
            and not [
                item
                for item in (block.get("course_items") or [])
                if isinstance(item, dict)
                and (str(item.get("line1") or "").strip() or str(item.get("line2") or "").strip())
            ]
        ):
            continue
        prepared_blocks.append(block)
    if static_languages and not has_languages:
        prepared_blocks.append(
            {
                "section": "languages",
                "title": _pdf_section_title("languages"),
                "kind": "languages",
                "language_items": _group_ats_language_items([dict(item) for item in static_languages]),
                "list_items": [],
                "course_items": [],
                "paragraph_text": "",
                "timeline_items": [],
                "personal_items": [],
            }
        )
    return prepared_blocks


def _looks_like_school_education(row: dict) -> bool:
    haystack = _norm(
        " ".join(
            [
                str(row.get("title") or ""),
                str(row.get("subtitle") or ""),
                " ".join(str(item or "") for item in (row.get("bullets") or [])),
            ]
        )
    )
    if not haystack:
        return False
    school_markers = (
        "mittlere reife",
        "hauptschule",
        "realschule",
        "gymnasium",
        "abitur",
        "secondary school",
        "high school",
        "school",
        "schule",
    )
    return any(marker in haystack for marker in school_markers)


def _filter_ats_education_items(items: list) -> list[dict]:
    rows = [dict(row) for row in items if isinstance(row, dict)]
    if not rows:
        return []
    has_non_school = any(not _looks_like_school_education(row) for row in rows)
    if not has_non_school:
        return rows
    return [row for row in rows if not _looks_like_school_education(row)]


def _sort_ats_ordered_blocks(blocks: list[dict]) -> list[dict]:
    order = {
        "profile": 10,
        "skills": 20,
        "experience": 30,
        "projects": 40,
        "current_development": 50,
        "education": 60,
        "languages": 70,
        "courses": 80,
        "soft_skills": 90,
        "links": 100,
    }
    return [
        block
        for _order, _index, block in sorted(
            (
                (order.get(str(block.get("section") or "").strip(), 500), index, block)
                for index, block in enumerate(blocks)
                if isinstance(block, dict)
            ),
            key=lambda row: (row[0], row[1]),
        )
    ]


def prepare_resume_model_for_ats(*, model: dict, profile=None) -> dict:
    if not isinstance(model, dict):
        return {}
    try:
        prepared = json.loads(json.dumps(model, ensure_ascii=False))
    except (TypeError, ValueError):
        prepared = dict(model)

    prepared["ats_contact_items"] = _prepare_ats_contact_items(
        [str(item or "").strip() for item in (prepared.get("ats_contact_items") or [])]
    )

    static_languages = _profile_builder_static_language_items(profile) if profile is not None else []
    prepared["sidebar_blocks"] = _prepare_ats_blocks(
        [dict(block) for block in (prepared.get("sidebar_blocks") or []) if isinstance(block, dict)],
        static_languages=static_languages,
    )
    prepared["main_blocks"] = _prepare_ats_blocks(
        [dict(block) for block in (prepared.get("main_blocks") or []) if isinstance(block, dict)],
        static_languages=[],
    )
    ordered_source = [dict(block) for block in (prepared.get("ordered_blocks") or []) if isinstance(block, dict)]
    if not ordered_source:
        ordered_source = [
            *[dict(block) for block in (prepared.get("main_blocks") or []) if isinstance(block, dict)],
            *[dict(block) for block in (prepared.get("sidebar_blocks") or []) if isinstance(block, dict)],
        ]
    prepared["ordered_blocks"] = _sort_ats_ordered_blocks(_prepare_ats_blocks(
        [block for block in ordered_source if str(block.get("section") or "").strip() != "hobbies"],
        static_languages=static_languages,
    ))
    return prepared
