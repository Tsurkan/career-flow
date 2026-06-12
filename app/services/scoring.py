import re
from typing import List, Optional, Tuple

from app.config import settings


# ====== TAGS / SKILLS ======

TAG_PATTERNS: List[Tuple[str, str]] = [
    ("python", r"\bpython\b"),
    ("java", r"\bjava\b"),
    ("spring", r"\bspring\b|\bspring boot\b"),
    ("django", r"\bdjango\b"),
    ("fastapi", r"\bfastapi\b"),
    ("sql", r"\bsql\b"),
    ("postgresql", r"\bpostgre(?:s|sql)\b"),
    ("mysql", r"\bmysql\b"),
    ("mongodb", r"\bmongo(db)?\b"),
    ("docker", r"\bdocker\b"),
    ("kubernetes", r"\bkubernetes\b|\bk8s\b"),
    ("rest", r"\brest\b|\brestful\b|\bapi\b"),
    ("microservices", r"\bmicroservice(s)?\b"),
    ("ci/cd", r"\bci/cd\b|\bjenkins\b|\bgitlab ci\b"),
    ("aws", r"\baws\b|\bamazon web services\b"),
    ("azure", r"\bazure\b"),
    ("gcp", r"\bgcp\b|\bgoogle cloud\b"),
]


# ====== EXCLUSIONS ======

_CYRILLIC_LATIN_LOOKALIKE_MAP = str.maketrans(
    {
        "а": "a",
        "А": "A",
        "е": "e",
        "Е": "E",
        "о": "o",
        "О": "O",
        "р": "p",
        "Р": "P",
        "с": "c",
        "С": "C",
        "х": "x",
        "Х": "X",
        "у": "y",
        "У": "Y",
        "к": "k",
        "К": "K",
        "м": "m",
        "М": "M",
        "т": "t",
        "Т": "T",
        "н": "h",
        "Н": "H",
        "в": "b",
        "В": "B",
    }
)


def _normalize_match_text(text: str) -> str:
    return str(text or "").translate(_CYRILLIC_LATIN_LOOKALIKE_MAP)


def _term_regex_piece(term: str) -> str:
    t = _normalize_match_text(term).strip()
    if not t:
        return ""
    # Word-boundary for plain terms, escaped piece for punctuation terms.
    if re.fullmatch(r"[A-Za-z0-9_]+", t):
        return rf"\b{re.escape(t)}\b"
    return re.escape(t)


def _compile_terms_regex(terms: tuple[str, ...]) -> re.Pattern:
    pieces = []
    for term in terms:
        piece = _term_regex_piece(term)
        if piece:
            pieces.append(piece)
    if not pieces:
        return re.compile(r"$^")
    return re.compile("|".join(pieces), re.IGNORECASE)


def _compile_partial_terms_regex(terms: tuple[str, ...]) -> re.Pattern:
    pieces = [
        re.escape(_normalize_match_text(str(term or "")).strip())
        for term in terms
        if str(term or "").strip()
    ]
    if not pieces:
        return re.compile(r"$^")
    return re.compile("|".join(pieces), re.IGNORECASE)


def _weighted_label(term: str) -> str:
    return str(term or "").strip()


def _compile_weighted_term_regex(term: str) -> re.Pattern:
    pieces = []
    piece = _term_regex_piece(str(term or "").strip())
    if piece:
        pieces.append(piece)
    if not pieces:
        return re.compile(r"$^")
    return re.compile("|".join(pieces), re.IGNORECASE)


def _norm_weighted_terms(values, default_weight: float = 0.0) -> tuple[tuple[str, float], ...]:
    out: list[tuple[str, float]] = []
    seen: set[str] = set()
    for raw in values or ():
        term = ""
        weight_raw = default_weight
        if isinstance(raw, dict):
            term = str(raw.get("term") or "").strip()
            weight_raw = raw.get("weight", default_weight)
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            term = str(raw[0] or "").strip()
            weight_raw = raw[1]
        else:
            text = str(raw or "").strip()
            if not text:
                continue
            term = text
            if ":" in text:
                left, _, right = text.rpartition(":")
                if left.strip():
                    term = left.strip()
                    weight_raw = right.strip()
        if not term:
            continue
        try:
            weight = float(weight_raw)
        except (TypeError, ValueError):
            weight = float(default_weight)
        clean_term = str(term or "").strip()
        if not clean_term:
            continue
        key = clean_term.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append((clean_term, weight))
    return tuple(out)


def _norm_terms(values: Optional[tuple[str, ...] | list[str]]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or ():
        s = str(raw or "").strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return tuple(out)


_EXCLUDE_TERMS: tuple[str, ...] = _norm_terms(tuple(settings.exclude_terms))
_EXCLUDE_PARTIAL_TERMS: tuple[str, ...] = _norm_terms(tuple(settings.exclude_partial_terms))
_SCORE_BONUS_TERMS: tuple[tuple[str, float], ...] = _norm_weighted_terms(
    tuple(settings.score_bonus_terms)
)
_SCORE_PENALTY_TERMS: tuple[tuple[str, float], ...] = _norm_weighted_terms(
    tuple(settings.score_penalty_terms)
)

EXCLUDE_PAT = _compile_terms_regex(_EXCLUDE_TERMS)
EXCLUDE_PARTIAL_PAT = _compile_partial_terms_regex(_EXCLUDE_PARTIAL_TERMS)
SCORE_BONUS_RULES: tuple[tuple[str, re.Pattern, float], ...] = tuple(
    (_weighted_label(term), _compile_weighted_term_regex(term), weight)
    for term, weight in _SCORE_BONUS_TERMS
)
SCORE_PENALTY_RULES: tuple[tuple[str, re.Pattern, float], ...] = tuple(
    (_weighted_label(term), _compile_weighted_term_regex(term), weight)
    for term, weight in _SCORE_PENALTY_TERMS
)


def set_runtime_filter_terms(
    *,
    exclude_terms: Optional[tuple[str, ...] | list[str]] = None,
    exclude_partial_terms: Optional[tuple[str, ...] | list[str]] = None,
    score_bonus_terms=None,
    score_penalty_terms=None,
) -> None:
    global _EXCLUDE_TERMS, _EXCLUDE_PARTIAL_TERMS
    global _SCORE_BONUS_TERMS, _SCORE_PENALTY_TERMS
    global EXCLUDE_PAT, EXCLUDE_PARTIAL_PAT
    global SCORE_BONUS_RULES, SCORE_PENALTY_RULES

    if exclude_terms is not None:
        _EXCLUDE_TERMS = _norm_terms(exclude_terms)
    if exclude_partial_terms is not None:
        _EXCLUDE_PARTIAL_TERMS = _norm_terms(exclude_partial_terms)
    if score_bonus_terms is not None:
        _SCORE_BONUS_TERMS = _norm_weighted_terms(score_bonus_terms)
    if score_penalty_terms is not None:
        _SCORE_PENALTY_TERMS = _norm_weighted_terms(score_penalty_terms)

    EXCLUDE_PAT = _compile_terms_regex(_EXCLUDE_TERMS)
    EXCLUDE_PARTIAL_PAT = _compile_partial_terms_regex(_EXCLUDE_PARTIAL_TERMS)
    SCORE_BONUS_RULES = tuple(
        (_weighted_label(term), _compile_weighted_term_regex(term), weight)
        for term, weight in _SCORE_BONUS_TERMS
    )
    SCORE_PENALTY_RULES = tuple(
        (_weighted_label(term), _compile_weighted_term_regex(term), weight)
        for term, weight in _SCORE_PENALTY_TERMS
    )


def get_runtime_filter_terms() -> dict[str, tuple[str, ...]]:
    return {
        "exclude_terms": tuple(_EXCLUDE_TERMS),
        "exclude_partial_terms": tuple(_EXCLUDE_PARTIAL_TERMS),
        "score_bonus_terms": tuple(
            {"term": term, "weight": weight} for term, weight in _SCORE_BONUS_TERMS
        ),
        "score_penalty_terms": tuple(
            {"term": term, "weight": weight} for term, weight in _SCORE_PENALTY_TERMS
        ),
    }


# ====== SENIORITY ======

SENIORITY_JUN = re.compile(r"\b(junior|berufseinsteiger|entry level|trainee)\b", re.IGNORECASE)
SENIORITY_SEN = re.compile(r"\b(senior|lead|principal|staff)\b", re.IGNORECASE)


# ====== LANGUAGE ======

LANG_DE = re.compile(r"\b(deutsch|kenntnisse der deutschen sprache|c1|b2)\b", re.IGNORECASE)
LANG_EN = re.compile(r"\b(english|fluent in english)\b", re.IGNORECASE)


# ====== CORE FUNCTIONS ======

def extract_tags(text: str) -> list[str]:
    text = text or ""
    found = []
    for tag, pat in TAG_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            found.append(tag)

    # Unique + stable order.
    result = []
    for tag in found:
        if tag not in result:
            result.append(tag)
    return result


def guess_language(text: str) -> str | None:
    if LANG_EN.search(text):
        return "en"
    if LANG_DE.search(text):
        return "de"

    # Weak language hint for sparse text.
    if re.search(r"\b(und|oder|kenntnisse|erfahrung|aufgaben)\b", text, re.IGNORECASE):
        return "de"
    return None


def guess_seniority(title: str) -> str | None:
    if SENIORITY_SEN.search(title or ""):
        return "senior"
    if SENIORITY_JUN.search(title or ""):
        return "junior"
    return None


def is_excluded(text: str) -> bool:
    text = _normalize_match_text(text)
    return bool(EXCLUDE_PAT.search(text) or EXCLUDE_PARTIAL_PAT.search(text))


def exclusion_matches(text: str) -> list[str]:
    text = _normalize_match_text(text)
    matches: list[str] = []
    seen: set[str] = set()

    for term in _EXCLUDE_TERMS:
        label = str(term or "").strip()
        if not label:
            continue
        piece = _term_regex_piece(label)
        if not piece:
            continue
        if not re.search(piece, text, re.IGNORECASE):
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        matches.append(label)

    for term in _EXCLUDE_PARTIAL_TERMS:
        label = str(term or "").strip()
        if not label:
            continue
        if not re.search(re.escape(label), text, re.IGNORECASE):
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        matches.append(label)

    return matches


def score_job(text: str) -> float:
    text = _normalize_match_text(text)
    score = 0.0

    for _label, pattern, weight in SCORE_BONUS_RULES:
        if pattern.search(text):
            score += weight

    for _label, pattern, weight in SCORE_PENALTY_RULES:
        if pattern.search(text):
            score += weight

    return score


def score_job_breakdown(text: str) -> list[str]:
    text = _normalize_match_text(text)
    parts: list[str] = []

    for label, pattern, weight in SCORE_BONUS_RULES:
        if not pattern.search(text):
            continue
        if float(weight).is_integer():
            weight_text = str(int(weight))
        else:
            weight_text = f"{weight:g}"
        parts.append(f"{label}+{weight_text}")
    for label, pattern, weight in SCORE_PENALTY_RULES:
        if not pattern.search(text):
            continue
        abs_weight = abs(weight)
        if float(abs_weight).is_integer():
            weight_text = str(int(abs_weight))
        else:
            weight_text = f"{abs_weight:g}"
        parts.append(f"{label}-{weight_text}")

    return parts
