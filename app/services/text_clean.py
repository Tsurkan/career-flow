from __future__ import annotations

import html
import re
from typing import Optional


_MOJIBAKE_MARKERS = ("Ã", "Â", "â", "Ð", "Ñ", "\ufffd")


def _mojibake_score(text: str) -> int:
    return sum(text.count(marker) for marker in _MOJIBAKE_MARKERS)


def _repair_common_mojibake(text: str) -> str:
    """
    Try to recover text when UTF-8 bytes were decoded as latin-1/cp1252.
    Keep the original text when a conversion does not improve marker score.
    """
    candidate = text
    baseline = _mojibake_score(candidate)
    if baseline == 0:
        return candidate

    for codec in ("latin1", "cp1252"):
        try:
            repaired = candidate.encode(codec, errors="strict").decode("utf-8", errors="strict")
        except UnicodeError:
            continue
        repaired_score = _mojibake_score(repaired)
        if repaired_score < baseline:
            candidate = repaired
            baseline = repaired_score
            if baseline == 0:
                break
    return candidate


def clean_html_text(text: Optional[str]) -> str:
    """
    Normalize job descriptions to plain text:
    - preserve basic line breaks from block tags
    - remove HTML tags
    - decode HTML entities
    - collapse noisy whitespace
    """
    if not text:
        return ""

    s = str(text)
    s = re.sub(r"<\s*br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"</\s*(p|div|h\d|li)\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*li[^>]*>", "- ", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = _repair_common_mojibake(s)
    s = s.replace("\xa0", " ")

    # keep meaningful paragraph breaks, remove noise spaces
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n[ \t]+", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()
