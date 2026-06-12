from __future__ import annotations

import re


_LEGAL_SUFFIXES = {
    "ag",
    "eg",
    "ev",
    "gbr",
    "gmbh",
    "kg",
    "ohg",
    "se",
    "ug",
}


def normalize_company_key(value: str | None) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    text = re.sub(r"[^0-9a-zäöüß]+", " ", text)
    parts = [part for part in text.split() if part]
    while parts and parts[-1] in _LEGAL_SUFFIXES:
        parts.pop()
    return " ".join(parts)
