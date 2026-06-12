from __future__ import annotations

import re
from typing import Iterable
import json
from json import JSONDecodeError

from rapidfuzz import fuzz as _fuzz


def _similarity(a: str, b: str) -> float:
    return float(_fuzz.token_sort_ratio(a, b))


_TERM_RE = re.compile(r"[A-Za-zА-Яа-яÄÖÜäöüß0-9+#./-]{2,}")

_STOPWORDS = {
    "and",
    "oder",
    "und",
    "mit",
    "für",
    "der",
    "die",
    "das",
    "den",
    "dem",
    "des",
    "ein",
    "eine",
    "einem",
    "einer",
    "in",
    "im",
    "am",
    "an",
    "auf",
    "zu",
    "zum",
    "zur",
    "von",
    "is",
    "are",
    "you",
    "wir",
    "sie",
    "du",
    "ihr",
    "dein",
    "your",
    "must",
    "have",
    "required",
    "requirement",
    "requirements",
    "erforderlich",
    "zwingend",
    "wünschenswert",
    "nice",
    "to",
    "job",
    "position",
    "rolle",
    "team",
    "profil",
    "experience",
    "erfahrung",
    "kenntnisse",
    "skills",
}

_NOISE_TERMS = {
    "m/w/d",
    "w/m/d",
    "d/m/w",
    "referenznummer",
    "unternehmensbeschreibung",
    "stellenbeschreibung",
    "aufgaben",
    "qualifikationen",
    "bewerbung",
    "bewerbungsunterlagen",
    "lebenslauf",
    "arbeitszeugnisse",
    "vermittlungsgutschein",
    "zeitarbeit",
    "arbeitsvermittlung",
    "pdf",
    "word",
    "format",
}

_GENERIC_REQUIREMENT_NOISE = {
    "erkennen",
    "eigenständig",
    "fehlermuster",
    "verbessern",
    "systeme",
    "fortlaufend",
    "diese",
    "teils",
    "kritischen",
    "komponenten",
    "erstellen",
    "integrieren",
    "unterschiedliche",
    "kunden",
    "kollegen",
    "täglichen",
    "taeglichen",
    "arbeit",
    "unterstützen",
    "unterstuetzen",
    "klären",
    "klaeren",
    "details",
    "störungen",
    "stoerungen",
    "motivierte",
    "qualifizierte",
    "arbeitsuchende",
    "erfolgreich",
    "allgemeines",
    "wichtigen",
    "gängigen",
    "gaengigen",
}

_MUST_TRIGGERS = (
    "must",
    "required",
    "requirement",
    "erforderlich",
    "zwingend",
    "du bringst mit",
    "wir erwarten",
    "kenntnisse in",
    "erfahrungen mit",
    "nicht fremd",
    "folgende technologien",
    "sie besitzen kenntnisse",
    "sie haben erfahrungen",
)
_NICE_TRIGGERS = (
    "nice to have",
    "plus",
    "wünschenswert",
    "von vorteil",
    "optional",
)

_PHRASES = (
    "spring boot",
    "rest api",
    "ci/cd",
    "machine learning",
    "data engineering",
    "data pipeline",
    "clean code",
    "micro services",
    "microservices",
    "kubernetes",
    "docker",
    "terraform",
    "postgresql",
    "postgres",
    "gitlab ci",
    "github actions",
    "azure",
    "aws",
    "gcp",
    "java",
    "python",
    "fastapi",
    "django",
    "flask",
    "sql",
)

_SYNONYM_GROUPS = {
    "postgresql": {"postgresql", "postgres", "psql"},
    "rest api": {"rest api", "rest", "api", "apis"},
    "ci/cd": {"ci/cd", "cicd", "gitlab ci", "github actions"},
    "kubernetes": {"kubernetes", "k8s"},
    "javascript": {"javascript", "js"},
}

_CLICHE_PHRASES = (
    "teamplayer",
    "schnelle auffassungsgabe",
    "hohe belastbarkeit",
    "sehr motiviert",
    "leidenschaftlich",
    "hardworking",
    "results-driven",
)

_STRONG_CLAIM_PHRASES = (
    "expert",
    "experte",
    "expertin",
    "senior",
    "führend",
    "umfangreiche erfahrung",
    "tiefgehende erfahrung",
)


_ALIAS_TO_CANON: dict[str, str] = {}
for canon, aliases in _SYNONYM_GROUPS.items():
    for term in aliases:
        _ALIAS_TO_CANON[term] = canon


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


_KNOWN_TECH_TERMS = {
    _normalize(term) for term in (
        list(_PHRASES)
        + list(_ALIAS_TO_CANON.keys())
        + list(_ALIAS_TO_CANON.values())
        + [
            "linux",
            "oracle",
            "postgres",
            "postgresql",
            "xml",
            "yaml",
            "json",
            "soap",
            "esb",
            "git",
            "maven",
            "jenkins",
            "sonarqube",
            "java",
            "spring",
            "spring boot",
            "perl",
            "python",
            "tcl",
            "sql",
            "oracle/postgres",
            "perl/python/tcl",
            "java/spring",
            "git/maven/jenkins/sonarqube",
            "web-ui",
            "web-uis",
            "web ui",
            "skriptsprachen",
            "workflowsysteme",
            "dsl",
            "glasfaser",
            "oss",
            "softwareentwickler",
            "entwickler",
            "developer",
            "engineer",
            "administrator",
            "architekt",
            "architect",
        ]
    )
}


def _merged_alias_to_canon(alias_to_canon_extra: dict[str, str] | None = None) -> dict[str, str]:
    out = dict(_ALIAS_TO_CANON)
    if alias_to_canon_extra:
        for alias, canon in alias_to_canon_extra.items():
            a = _normalize(alias).strip(".,;:()[]{}")
            c = _normalize(canon).strip(".,;:()[]{}")
            if not a or not c:
                continue
            out[a] = c
    return out


def _canonical_term(term: str, *, alias_to_canon_extra: dict[str, str] | None = None) -> str:
    norm = _normalize(term)
    norm = norm.strip(".,;:()[]{}")
    if not norm:
        return ""
    alias_to_canon = _merged_alias_to_canon(alias_to_canon_extra)
    return alias_to_canon.get(norm, norm)


def _contains_trigger(text: str, trigger: str) -> bool:
    norm_text = _normalize(text)
    norm_trigger = _normalize(trigger)
    if not norm_text or not norm_trigger:
        return False
    pattern = r"(?<![a-z0-9])" + re.escape(norm_trigger) + r"(?![a-z0-9])"
    return re.search(pattern, norm_text) is not None


def _is_noise_code(term: str) -> bool:
    clean = _normalize(term)
    if not clean:
        return True
    if re.fullmatch(r"[mwdivx]/[mwdivx]/[mwdivx]+", clean):
        return True
    if re.fullmatch(r"[a-z]?\d{2,}[a-z]?(?:-[a-z0-9]{2,})+", clean):
        return True
    return False


def _looks_like_role_term(term: str) -> bool:
    clean = _normalize(term)
    return any(
        clean.endswith(suffix)
        for suffix in (
            "entwickler",
            "developer",
            "engineer",
            "administrator",
            "architekt",
            "architect",
            "consultant",
            "analyst",
            "spezialist",
            "specialist",
        )
    )


def _is_requirement_term(term: str, *, alias_to_canon_extra: dict[str, str] | None = None) -> bool:
    clean = _canonical_term(term, alias_to_canon_extra=alias_to_canon_extra)
    if not clean:
        return False
    if clean in _STOPWORDS or clean in _NOISE_TERMS or clean in _GENERIC_REQUIREMENT_NOISE:
        return False
    if _is_noise_code(clean):
        return False
    if clean in _KNOWN_TECH_TERMS:
        return True
    if _looks_like_role_term(clean):
        return True
    if re.search(r"[+#/.-]", clean):
        return len(clean) >= 2 and clean not in _NOISE_TERMS
    if re.fullmatch(r"[a-z]{2,}", clean):
        return False
    return len(clean) >= 3


def _dedup(
    items: Iterable[str],
    *,
    limit: int = 24,
    alias_to_canon_extra: dict[str, str] | None = None,
) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        token = _canonical_term(raw, alias_to_canon_extra=alias_to_canon_extra)
        if not token or token in seen:
            continue
        seen.add(token)
        out.append(token)
        if len(out) >= limit:
            break
    return out


def _prefer_atomic_terms(
    items: Iterable[str],
    *,
    alias_to_canon_extra: dict[str, str] | None = None,
) -> list[str]:
    normalized = [
        _canonical_term(item, alias_to_canon_extra=alias_to_canon_extra)
        for item in items
        if _canonical_term(item, alias_to_canon_extra=alias_to_canon_extra)
    ]
    norm_set = set(normalized)
    out: list[str] = []
    for term in normalized:
        if "/" in term:
            parts = [
                _canonical_term(part, alias_to_canon_extra=alias_to_canon_extra)
                for part in term.split("/")
            ]
            parts = [part for part in parts if part]
            if len(parts) >= 2 and all(part in norm_set for part in parts):
                continue
        out.append(term)
    return _dedup(out, limit=len(out) or 1, alias_to_canon_extra=alias_to_canon_extra)


def extract_terms(
    text: str,
    *,
    limit: int = 40,
    alias_to_canon_extra: dict[str, str] | None = None,
) -> list[str]:
    source = text or ""
    normalized = _normalize(source)
    terms: list[str] = []

    padded = f" {normalized} "
    for phrase in _PHRASES:
        p = _canonical_term(phrase, alias_to_canon_extra=alias_to_canon_extra)
        if f" {p} " in padded:
            terms.append(p)

    for token in _TERM_RE.findall(source):
        norm = _canonical_term(token, alias_to_canon_extra=alias_to_canon_extra)
        if len(norm) < 2 or norm in _STOPWORDS or norm in _NOISE_TERMS or _is_noise_code(norm):
            continue
        terms.append(norm)
        if "/" in token:
            for part in token.split("/"):
                part_norm = _canonical_term(part, alias_to_canon_extra=alias_to_canon_extra)
                if (
                    len(part_norm) >= 2
                    and part_norm not in _STOPWORDS
                    and part_norm not in _NOISE_TERMS
                    and not _is_noise_code(part_norm)
                ):
                    terms.append(part_norm)

    return _dedup(terms, limit=limit, alias_to_canon_extra=alias_to_canon_extra)


def _split_segments(text: str) -> list[str]:
    source = text or ""
    out: list[str] = []
    for row in source.splitlines():
        row = row.strip()
        if not row:
            continue
        for chunk in re.split(r"[.;•]", row):
            chunk = chunk.strip()
            if chunk:
                out.append(chunk)
    return out


def extract_requirement_buckets(
    text: str,
    *,
    title: str = "",
    extra_must_triggers: Iterable[str] | None = None,
    alias_to_canon_extra: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    buckets: dict[str, list[str]] = {
        "must": [],
        "nice": [],
        "context": [],
        "seniority": [],
        "contract_type": [],
        "work_mode": [],
        "legal": [],
    }

    must_triggers = list(_MUST_TRIGGERS)
    for trigger in extra_must_triggers or []:
        val = _normalize(str(trigger or ""))
        if val:
            must_triggers.append(val)

    for term in extract_terms(title or "", limit=8, alias_to_canon_extra=alias_to_canon_extra):
        buckets["must"].append(term)

    for segment in _split_segments(text):
        lower = _normalize(segment)
        bucket = "context"
        if any(_contains_trigger(lower, trigger) for trigger in must_triggers):
            bucket = "must"
        elif any(_contains_trigger(lower, trigger) for trigger in _NICE_TRIGGERS):
            bucket = "nice"
        segment_terms = extract_terms(segment, limit=12, alias_to_canon_extra=alias_to_canon_extra)
        if bucket in {"must", "nice"}:
            segment_terms = [
                term
                for term in segment_terms
                if _is_requirement_term(term, alias_to_canon_extra=alias_to_canon_extra)
            ]
        buckets[bucket].extend(segment_terms)

        if any(x in lower for x in ("junior", "mid", "senior", "lead", "principal")):
            if "junior" in lower:
                buckets["seniority"].append("junior")
            if "mid" in lower:
                buckets["seniority"].append("mid")
            if "senior" in lower:
                buckets["seniority"].append("senior")
            if "lead" in lower:
                buckets["seniority"].append("lead")
            if "principal" in lower:
                buckets["seniority"].append("principal")

        if any(x in lower for x in ("remote", "hybrid", "onsite", "vor ort", "home office")):
            if "remote" in lower or "home office" in lower:
                buckets["work_mode"].append("remote")
            if "hybrid" in lower:
                buckets["work_mode"].append("hybrid")
            if "onsite" in lower or "vor ort" in lower:
                buckets["work_mode"].append("onsite")

        if any(x in lower for x in ("permanent", "befristet", "contract", "freelance", "vollzeit", "teilzeit")):
            if "permanent" in lower or "unbefristet" in lower:
                buckets["contract_type"].append("permanent")
            if "befristet" in lower:
                buckets["contract_type"].append("fixed_term")
            if "freelance" in lower:
                buckets["contract_type"].append("freelance")
            if "vollzeit" in lower:
                buckets["contract_type"].append("full_time")
            if "teilzeit" in lower:
                buckets["contract_type"].append("part_time")

        if any(x in lower for x in ("visa", "work permit", "arbeitserlaubnis", "eu citizenship", "deutsch", "german c1")):
            if "visa" in lower:
                buckets["legal"].append("visa")
            if "work permit" in lower or "arbeitserlaubnis" in lower:
                buckets["legal"].append("work_permit")
            if "eu citizenship" in lower:
                buckets["legal"].append("eu_citizenship")
            if "deutsch" in lower or "german c1" in lower:
                buckets["legal"].append("german_language")

    for key in ("must", "nice", "context"):
        buckets[key] = _dedup(
            buckets[key],
            limit=24,
            alias_to_canon_extra=alias_to_canon_extra,
        )
        buckets[key] = _prefer_atomic_terms(
            buckets[key],
            alias_to_canon_extra=alias_to_canon_extra,
        )
    for key in ("seniority", "contract_type", "work_mode", "legal"):
        buckets[key] = _dedup(buckets[key], limit=8)
    return buckets


def profile_evidence_text(profile: object | None) -> str:
    if not profile:
        return ""
    parts: list[str] = []
    for field in ("full_name", "email", "phone", "city", "links_text"):
        value = getattr(profile, field, None)
        if value and str(value).strip():
            parts.append(str(value).strip())
    raw_builder = str(getattr(profile, "resume_builder_payload_json", "") or "").strip()
    if raw_builder:
        try:
            payload = json.loads(raw_builder)
        except JSONDecodeError:
            payload = {}
        if isinstance(payload, dict):
            blocks = payload.get("blocks")
            if isinstance(blocks, list):
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    section = str(block.get("section") or "").strip().lower()
                    kind = str(block.get("kind") or "").strip().lower()
                    items = block.get("items") if isinstance(block.get("items"), list) else []
                    if section == "profile" and kind == "paragraph":
                        for raw in items:
                            text = str(raw or "").strip()
                            if text and text not in parts:
                                parts.append(text)
                    elif section == "languages":
                        lang_tokens: list[str] = []
                        for raw in items:
                            if isinstance(raw, dict):
                                name = str(raw.get("name") or "").strip()
                                level = str(raw.get("level") or "").strip()
                                if name:
                                    lang_tokens.append(f"{name} ({level})" if level else name)
                        if lang_tokens:
                            joined = ", ".join(lang_tokens)
                            if joined not in parts:
                                parts.append(joined)
    return "\n".join(parts)


def _match_term(
    requirement: str,
    candidates: list[str],
    *,
    alias_to_canon_extra: dict[str, str] | None = None,
) -> bool:
    req = _canonical_term(requirement, alias_to_canon_extra=alias_to_canon_extra)
    if not req:
        return False
    req_parts = [p for p in req.split(" ") if len(p) >= 3]
    for candidate in candidates:
        cand = _canonical_term(candidate, alias_to_canon_extra=alias_to_canon_extra)
        if not cand:
            continue
        if cand == req:
            return True
        if len(req) >= 4 and (req in cand or cand in req):
            return True
        if req_parts and all(part in cand for part in req_parts):
            return True
        if _similarity(req, cand) >= 90:
            return True
    return False


def build_requirement_coverage(
    requirements: dict[str, list[str]],
    text: str,
    *,
    alias_to_canon_extra: dict[str, str] | None = None,
) -> dict:
    must = _dedup(
        requirements.get("must") or [],
        limit=32,
        alias_to_canon_extra=alias_to_canon_extra,
    )
    nice = _dedup(
        requirements.get("nice") or [],
        limit=32,
        alias_to_canon_extra=alias_to_canon_extra,
    )
    candidates = extract_terms(
        text or "",
        limit=220,
        alias_to_canon_extra=alias_to_canon_extra,
    )

    matched_must = [
        term
        for term in must
        if _match_term(term, candidates, alias_to_canon_extra=alias_to_canon_extra)
    ]
    matched_nice = [
        term
        for term in nice
        if _match_term(term, candidates, alias_to_canon_extra=alias_to_canon_extra)
    ]
    missing_must = [term for term in must if term not in matched_must]
    missing_nice = [term for term in nice if term not in matched_nice]

    must_total = len(must)
    nice_total = len(nice)
    must_pct = int(round((len(matched_must) / must_total) * 100)) if must_total else 100
    nice_pct = int(round((len(matched_nice) / nice_total) * 100)) if nice_total else 100

    return {
        "must_total": must_total,
        "nice_total": nice_total,
        "must_matched": matched_must,
        "nice_matched": matched_nice,
        "must_missing": missing_must,
        "nice_missing": missing_nice,
        "must_coverage_pct": must_pct,
        "nice_coverage_pct": nice_pct,
    }


def find_cliche_phrases(text: str) -> list[str]:
    low = _normalize(text)
    found = [phrase for phrase in _CLICHE_PHRASES if phrase in low]
    return _dedup(found, limit=8)


def find_strong_claim_phrases(text: str) -> list[str]:
    low = _normalize(text)
    found = [phrase for phrase in _STRONG_CLAIM_PHRASES if phrase in low]
    return _dedup(found, limit=8)


def extract_unclear_phrases(
    requirements: dict[str, list[str]],
    *,
    known_terms: Iterable[str] | None = None,
) -> list[str]:
    known = {(_normalize(term)) for term in (known_terms or []) if _normalize(term)}
    unresolved: list[str] = []
    for term in (requirements.get("must") or []):
        clean = _normalize(term)
        if len(clean) < 4:
            continue
        if clean in known:
            continue
        if clean in _STOPWORDS:
            continue
        unresolved.append(clean)
    return _dedup(unresolved, limit=20)
