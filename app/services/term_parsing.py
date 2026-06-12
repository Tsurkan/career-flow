from __future__ import annotations

import re


def split_or_terms(
    value: str,
    *,
    lowercase: bool = False,
    min_len: int = 1,
    dedupe_case_insensitive: bool = False,
) -> list[str]:
    if not value:
        return []

    text = str(value)
    if lowercase:
        text = text.lower()

    parts = re.split(r"\bor\b|[,\n;|]+", text, flags=re.IGNORECASE)
    return _normalize_terms(
        parts,
        min_len=min_len,
        dedupe_case_insensitive=dedupe_case_insensitive,
    )


def split_csv_terms(
    value: str,
    *,
    dedupe_case_insensitive: bool = True,
) -> list[str]:
    if not value:
        return []
    parts = re.split(r"[,\n;|]+", str(value))
    return _normalize_terms(
        parts,
        min_len=1,
        dedupe_case_insensitive=dedupe_case_insensitive,
    )


def join_or_terms(terms: list[str]) -> str:
    if not terms:
        return ""
    return " OR ".join(terms)


def compose_or_terms(values: list[str]) -> str:
    merged: list[str] = []
    for value in values:
        for term in split_or_terms(value):
            if term not in merged:
                merged.append(term)
    return join_or_terms(merged)


def _normalize_terms(
    raw_terms: list[str],
    *,
    min_len: int,
    dedupe_case_insensitive: bool,
) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    for raw in raw_terms:
        term = (raw or "").strip()
        if len(term) < max(1, int(min_len or 1)):
            continue

        key = term.lower() if dedupe_case_insensitive else term
        if key in seen:
            continue
        seen.add(key)
        out.append(term)

    return out
