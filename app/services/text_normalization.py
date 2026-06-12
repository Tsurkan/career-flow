from __future__ import annotations

import re
import unicodedata

_MOJIBAKE_PAIR_RE = re.compile(
    r"(?:[РСГ][\u00a0-\u00bf\u0402-\u040f\u0452-\u045f\u2013-\u2022\u2026\u2030\u2039\u203a])"
    r"|(?:[ÃÂ][\u0080-\u00bf])"
    r"|(?:â[\u0080-\u00bf\u2018-\u203a])"
)
_CONTROL_RE = re.compile(r"[\x01-\x08\x0b\x0c\x0e-\x1f]")


def clean_text_basic(value: str) -> str:
    text = (value or "").replace("\x00", "").replace("\ufeff", "")
    text = _CONTROL_RE.sub("", text)
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return "\n".join([line for line in lines if line]).strip()


def text_quality_score(text: str) -> int:
    sample = (text or "").strip()
    if not sample:
        return 0
    controls = len(re.findall(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", sample))
    words = len(re.findall(r"[A-Za-zА-Яа-яÄÖÜäöüß]{3,}", sample))
    alpha = sum(ch.isalpha() for ch in sample)
    mojibake_penalty = (len(_MOJIBAKE_PAIR_RE.findall(sample)) + sample.count("\ufffd")) * 120
    return (words * 20) + min(alpha, 8000) - (controls * 200) - mojibake_penalty


def best_text_variant(text: str) -> str:
    raw = _CONTROL_RE.sub("", (text or "").replace("\x00", "").replace("\ufeff", ""))
    base = clean_text_basic(raw)
    if not base:
        return ""

    candidates = [base]
    for encoding in ("cp1251", "latin1"):
        try:
            repaired = raw.encode(encoding).decode("utf-8")
        except UnicodeError:
            continue
        repaired = clean_text_basic(repaired)
        if repaired:
            candidates.append(repaired)
    return max(candidates, key=text_quality_score)


def normalize_for_match(value: str) -> str:
    text = best_text_variant(value)
    text = unicodedata.normalize("NFKD", str(text or "").strip().lower())
    text = text.replace("ß", "ss")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"\s+", " ", text)
    return text.strip()
