from __future__ import annotations

import re
from pathlib import Path

from app.services.profile_resume_import_core import (
    _month_token_pattern,
    _norm_heading_text,
)
from app.services.text_normalization import best_text_variant, text_quality_score

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover
    PdfReader = None

try:
    import pdfplumber
except Exception:  # pragma: no cover
    pdfplumber = None


def extract_pdf_text(file_path: str) -> str:
    template_text = _extract_known_resume_template_text(file_path)
    if template_text:
        return template_text

    candidates: list[str] = []

    if PdfReader is not None:
        try:
            reader = PdfReader(file_path)
            chunks: list[str] = []
            for page in reader.pages[:8]:
                page_text = page.extract_text() or ""
                if page_text.strip():
                    chunks.append(page_text)
            text = "\n".join(chunks).strip()
            if text:
                candidates.append(best_text_variant(text))
        except Exception:
            pass

    if pdfplumber is not None:
        try:
            chunks = []
            with pdfplumber.open(file_path) as pdf:
                for page in pdf.pages[:8]:
                    page_text = page.extract_text(layout=True) or ""
                    if page_text.strip():
                        chunks.append(page_text)
            text = "\n".join(chunks).strip()
            if text:
                candidates.append(best_text_variant(text))
        except Exception:
            pass

    if candidates:
        return max(candidates, key=text_quality_score)

    raw = Path(file_path).read_bytes().decode("latin1", errors="ignore")
    found = re.findall(r"\(([^()]*)\)\s*Tj", raw)
    if not found:
        found = re.findall(r"\(([^()]*)\)", raw)
    return best_text_variant("\n".join(found).strip())


def _group_pdf_words_into_lines(words: list[dict], *, x_min=None, x_max=None, tol: float = 3.0) -> list[str]:
    items: list[dict] = []
    for word in words:
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        x0 = float(word.get("x0") or 0.0)
        top = float(word.get("top") or 0.0)
        if x_min is not None and x0 < x_min:
            continue
        if x_max is not None and x0 >= x_max:
            continue
        items.append({"top": top, "x0": x0, "text": text})

    items.sort(key=lambda row: (round(row["top"], 1), row["x0"]))
    if not items:
        return []

    grouped: list[list[dict]] = []
    current: list[dict] = []
    current_top: float | None = None
    for item in items:
        if current_top is None or abs(item["top"] - current_top) <= tol:
            current.append(item)
            current_top = item["top"] if current_top is None else (current_top + item["top"]) / 2.0
            continue
        grouped.append(current)
        current = [item]
        current_top = item["top"]
    if current:
        grouped.append(current)

    lines: list[str] = []
    for row in grouped:
        row.sort(key=lambda item: item["x0"])
        line = " ".join(item["text"] for item in row).strip()
        if line:
            lines.append(re.sub(r"\s+", " ", line))
    return lines


def _split_known_sections(lines: list[str], heading_map: dict[str, str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current: str | None = None
    for raw in lines:
        line = re.sub(r"\s+", " ", str(raw or "").strip())
        if not line:
            continue
        mapped = heading_map.get(_norm_heading_text(line))
        if mapped:
            current = mapped
            out.setdefault(current, [])
            continue
        if current:
            out.setdefault(current, []).append(line)
    return out


def _is_probable_name_line(line: str) -> bool:
    words = [word for word in re.split(r"\s+", str(line or "").strip()) if word]
    if len(words) < 2 or len(words) > 4:
        return False
    if any(any(ch.isdigit() for ch in word) for word in words):
        return False
    upper_words = [word for word in words if word == word.upper()]
    return len(upper_words) == len(words)


def _split_compact_timeline_line(line: str) -> tuple[str, str] | None:
    text = re.sub(r"\s+", " ", str(line or "").strip())
    if not text:
        return None
    month = _month_token_pattern()
    full = re.match(
        rf"^(?P<start>{month}\s+\d{{4}})\s*-\s*(?P<end>{month}\s+\d{{4}}|{month})\s+(?P<title>.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if full:
        date = f"{full.group('start')} - {full.group('end')}"
        title = full.group("title").strip()
        return date, title
    partial = re.match(
        rf"^(?P<start>{month}\s+\d{{4}})\s*-\s+(?P<title>.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if partial:
        return partial.group("start").strip(), partial.group("title").strip()
    return None


def _normalize_template_timeline_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    idx = 0
    while idx < len(lines):
        line = re.sub(r"\s+", " ", str(lines[idx] or "").strip())
        if not line:
            idx += 1
            continue

        split = _split_compact_timeline_line(line)
        if split:
            date_text, title_text = split
            consumed_next = False
            if idx + 1 < len(lines):
                next_line = re.sub(r"\s+", " ", str(lines[idx + 1] or "").strip())
                if next_line.startswith("Gegenwärtig "):
                    date_text = f"{date_text} - Gegenwärtig"
                    next_line = next_line[len("Gegenwärtig "):].strip()
                    consumed_next = True
                    if next_line:
                        out.extend([date_text, title_text, next_line])
                    else:
                        out.extend([date_text, title_text])
                else:
                    out.extend([date_text, title_text])
            else:
                out.extend([date_text, title_text])
            idx += 2 if consumed_next else 1
            continue

        out.append(line)
        idx += 1
    return out


def _extract_known_resume_template_text(file_path: str) -> str:
    if pdfplumber is None:
        return ""

    left_heading_map = {
        "personliche daten": "personal_data",
        "persoenliche daten": "personal_data",
        "fahigkeiten": "skills",
        "kurse": "courses",
        "soft skills": "soft_skills",
        "hobbys": "hobbies",
        "sprachen": "languages",
    }
    main_heading_map = {
        "meine erfahrungen": "experience",
        "bildung": "education",
    }

    left_sections: dict[str, list[str]] = {}
    main_profile_lines: list[str] = []
    main_experience_lines: list[str] = []
    main_education_lines: list[str] = []
    mode = "profile"

    try:
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages[:4]:
                words = page.extract_words(use_text_flow=False, keep_blank_chars=False) or []
                if not words:
                    continue
                left_lines = _group_pdf_words_into_lines(words, x_max=170)
                main_lines = _group_pdf_words_into_lines(words, x_min=170)

                for key, values in _split_known_sections(left_lines, left_heading_map).items():
                    left_sections.setdefault(key, []).extend(values)

                for raw in main_lines:
                    line = re.sub(r"\s+", " ", str(raw or "").strip())
                    if not line:
                        continue
                    mapped = main_heading_map.get(_norm_heading_text(line))
                    if mapped:
                        mode = mapped
                        continue
                    if mode == "profile":
                        main_profile_lines.append(line)
                    elif mode == "experience":
                        main_experience_lines.append(line)
                    elif mode == "education":
                        main_education_lines.append(line)
    except Exception:
        return ""

    if not left_sections or not main_experience_lines:
        return ""

    profile_lines = [line for line in main_profile_lines if not _is_probable_name_line(line)]
    experience_lines = _normalize_template_timeline_lines(main_experience_lines)
    education_lines = _normalize_template_timeline_lines(main_education_lines)

    sections: list[tuple[str, list[str]]] = [
        ("PERSÖNLICHE DATEN", left_sections.get("personal_data") or []),
        ("FÄHIGKEITEN", left_sections.get("skills") or []),
        ("PERSÖNLICHES PROFIL", profile_lines),
        ("MEINE ERFAHRUNGEN", experience_lines),
        ("KURSE", left_sections.get("courses") or []),
        ("SOFT SKILLS", left_sections.get("soft_skills") or []),
        ("HOBBYS", left_sections.get("hobbies") or []),
        ("SPRACHEN", left_sections.get("languages") or []),
        ("BILDUNG", education_lines),
    ]

    out_lines: list[str] = []
    for title, values in sections:
        clean_values = [re.sub(r"\s+", " ", str(value or "").strip()) for value in values if str(value or "").strip()]
        if not clean_values:
            continue
        out_lines.append(title)
        out_lines.extend(clean_values)

    return best_text_variant("\n".join(out_lines).strip()) if out_lines else ""
