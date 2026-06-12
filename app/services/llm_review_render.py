from __future__ import annotations

import re


def normalize_personal_data_line(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = re.sub(
        r"\[([^\]]+)\]\(mailto:[^)]+\)",
        lambda match: (match.group(1) or "").strip(),
        text,
        flags=re.IGNORECASE,
    )
    return text


def _looks_like_person_name(text: str) -> bool:
    clean = str(text or "").strip()
    if not clean or ":" in clean or "@" in clean or re.search(r"\d", clean):
        return False
    parts = [part for part in re.split(r"\s+", clean) if part]
    if len(parts) < 2 or len(parts) > 4:
        return False
    return all(re.match(r"^[A-ZА-ЯÄÖÜ][A-Za-zА-Яа-яÄÖÜäöüß'`.-]+$", part) for part in parts)


def _render_personal_data_block(output: dict) -> list[str]:
    def _display_personal_line(raw: str) -> str:
        return normalize_personal_data_line(raw)

    lines: list[str] = []
    name_value = ""
    for row in list(output.get("personal_data") or []):
        text = _display_personal_line(str(row or ""))
        low = text.lower()
        if low.startswith("name:"):
            name_value = text.split(":", 1)[1].strip()
        if low.startswith(("zielposition:", "target role:", "zielrolle:")):
            continue
        if _looks_like_person_name(text):
            name_value = text
            continue
        if text:
            lines.append(text)
    if name_value:
        lines = [line for line in lines if line != name_value]
    if not lines:
        return []
    return ["Persönliche Daten", *[f"- {line}" for line in lines]]


def _render_headline_block(output: dict) -> list[str]:
    headline = str(output.get("headline") or "").strip()
    if not headline:
        return []
    return [f"Zielposition: {headline}"]


def _render_paragraph_block(title: str, values: list[str]) -> list[str]:
    rows = [str(x).strip() for x in values if str(x).strip()]
    if not rows:
        return []
    return [title, *rows]


def _render_list_block(title: str, values: list[str]) -> list[str]:
    rows = [str(x).strip() for x in values if str(x).strip()]
    if not rows:
        return []
    return [title, *[f"- {row}" for row in rows]]


def _render_timeline_block(title: str, values: list[dict]) -> list[str]:
    rows: list[str] = [title]
    added = False
    for row in values or []:
        if not isinstance(row, dict):
            continue
        date = str(row.get("date") or "").strip()
        entry_title = str(row.get("title") or "").strip()
        subtitle = str(row.get("subtitle") or "").strip()
        bullets = [str(x).strip() for x in (row.get("bullets") or []) if str(x).strip()]
        if not date and not entry_title and not subtitle and not bullets:
            continue
        head_parts = [part for part in (date, entry_title, subtitle) if part]
        if head_parts:
            rows.append(" | ".join(head_parts))
            added = True
        for bullet in bullets:
            rows.append(f"- {bullet}")
            added = True
        if bullets or head_parts:
            rows.append("")
    while rows and not rows[-1].strip():
        rows.pop()
    return rows if added else []


def _normalize_letter_paragraph(raw: str) -> str:
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if not text:
        return ""
    match = re.search(r"[A-Za-zА-Яа-яÄÖÜäöüß]", text)
    if match:
        idx = match.start()
        text = text[:idx] + text[idx].upper() + text[idx + 1 :]
    if text[-1] not in ".!?,:":
        text += "."
    return text


def _lowercase_after_salutation(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    match = re.search(r"[A-Za-zА-Яа-яÄÖÜäöüß]", text)
    if not match:
        return text
    idx = match.start()
    first_word_match = re.match(r"[A-Za-zА-Яа-яÄÖÜäöüß]+", text[idx:])
    first_word = (first_word_match.group(0) if first_word_match else "").lower()
    if first_word not in {
        "mit",
        "ich",
        "gerne",
        "besonders",
        "durch",
        "meine",
        "mein",
        "aufgrund",
        "zusätzlich",
    }:
        return text
    return text[:idx] + text[idx].lower() + text[idx + 1 :]


def _looks_like_salutation(text: str) -> bool:
    low = str(text or "").strip().lower()
    return low.startswith(("sehr geehrte", "sehr geehrter", "guten tag", "hallo", "liebe", "lieber"))


def _looks_like_signoff(text: str) -> bool:
    low = str(text or "").strip().lower()
    return "mit freundlichen" in low or "freundliche gr" in low


def _as_salutation_line(text: str) -> str:
    clean = str(text or "").strip().rstrip(".!?,:")
    return f"{clean},"


def _as_signoff_line(text: str) -> str:
    return str(text or "").strip().rstrip(".!?,:")


def render_resume_output_text(output: dict) -> str:
    sections: list[list[str]] = []
    sections.append(_render_headline_block(output))
    sections.append(_render_personal_data_block(output))
    sections.append(_render_paragraph_block("Profil", list(output.get("summary") or [])))
    sections.append(_render_timeline_block("Berufserfahrung", list(output.get("experience") or [])))
    sections.append(_render_timeline_block("Aktuelle Entwicklung in Deutschland", list(output.get("current_development") or [])))
    sections.append(_render_timeline_block("Projekte", list(output.get("projects") or [])))
    sections.append(_render_list_block("Kenntnisse", list(output.get("skills") or [])))
    sections.append(_render_timeline_block("Bildung", list(output.get("education") or [])))
    sections.append(_render_list_block("Sprachen", list(output.get("languages") or [])))
    sections.append(_render_list_block("Zertifikate und Kurse", list(output.get("courses_certificates") or [])))
    sections.append(_render_list_block("Soft Skills", list(output.get("soft_skills") or [])))
    sections.append(_render_list_block("Links", list(output.get("links") or [])))
    chunks = ["\n".join(block).strip() for block in sections if block]
    return "\n\n".join(chunk for chunk in chunks if chunk).strip()


def render_letter_output_text(output: dict, *, signature_name: str = "") -> str:
    sections = {
        key: [_normalize_letter_paragraph(row) for row in (output.get(key) or []) if str(row).strip()]
        for key in ("opening", "body_fit", "body_gap", "closing")
    }
    sections = {key: [row for row in rows if row] for key, rows in sections.items()}
    if not any(sections.values()):
        return ""

    opening = list(sections.get("opening") or [])
    closing = list(sections.get("closing") or [])
    salutation = "Sehr geehrte Damen und Herren,"
    signoff = "Mit freundlichen Grüßen"

    if opening and _looks_like_salutation(opening[0]):
        salutation = _as_salutation_line(opening.pop(0))
    if closing and _looks_like_signoff(closing[-1]):
        signoff = _as_signoff_line(closing.pop(-1))

    paragraphs: list[str] = [salutation]
    first_body_paragraph = True
    for chunk in (opening, sections.get("body_fit") or [], sections.get("body_gap") or [], closing):
        for row in chunk:
            if first_body_paragraph:
                row = _lowercase_after_salutation(row)
                first_body_paragraph = False
            paragraphs.append(row)
    signoff_block = signoff
    signature_value = str(signature_name or "").strip()
    if signature_value:
        signoff_block = f"{signoff}\n{signature_value}"
    paragraphs.append(signoff_block)
    return "\n\n".join([row for row in paragraphs if row]).strip()
