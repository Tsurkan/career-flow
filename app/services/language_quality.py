from __future__ import annotations

import re

WEAK_PHRASES_DE = (
    "mit großem interesse",
    "hiermit bewerbe ich mich",
    "teamfähig und belastbar",
)
MAX_SENTENCE_WORDS = 38


def _sentences(text: str) -> list[str]:
    return [row.strip() for row in re.split(r"(?<=[.!?])\s+", str(text or "").strip()) if row.strip()]


def evaluate_de_text_quality(text: str, *, optional_checker_enabled: bool = False) -> dict:
    source = str(text or "").strip()
    issues: list[dict] = []
    if not source:
        return {
            "ok": True,
            "issues": [],
            "checker": {"enabled": bool(optional_checker_enabled), "available": False},
        }

    lowered = source.lower()
    for phrase in WEAK_PHRASES_DE:
        count = lowered.count(phrase)
        if count >= 2:
            issues.append(
                {
                    "code": "repeated_weak_phrase",
                    "severity": "warn",
                    "message": f"Repeated weak phrase: {phrase}.",
                }
            )

    for sentence in _sentences(source):
        words = re.findall(r"\b[\wäöüÄÖÜß-]+\b", sentence)
        if len(words) > MAX_SENTENCE_WORDS:
            issues.append(
                {
                    "code": "sentence_too_long",
                    "severity": "warn",
                    "message": f"Long German sentence ({len(words)} words).",
                }
            )
            break

    if re.search(r"\s+[,.!?;:]", source):
        issues.append(
            {
                "code": "punctuation_spacing",
                "severity": "info",
                "message": "Punctuation spacing looks unusual.",
            }
        )

    for sentence in _sentences(source):
        first_word = re.search(r"[A-Za-zÄÖÜäöüß]", sentence)
        if first_word and sentence[first_word.start()].islower():
            issues.append(
                {
                    "code": "sentence_capitalization",
                    "severity": "info",
                    "message": "Sentence may start with lowercase text.",
                }
            )
            break

    return {
        "ok": not any(issue.get("severity") == "block" for issue in issues),
        "issues": issues,
        "checker": {"enabled": bool(optional_checker_enabled), "available": False},
    }
