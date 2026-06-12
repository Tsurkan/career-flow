from __future__ import annotations

import json
from json import JSONDecodeError
import re
from collections import defaultdict
from typing import Iterable

from sqlalchemy import func

from app.models import (
    CandidateProfile,
    CandidateProject,
    CandidateSkill,
    CandidateUnclearPhrase,
)
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id


CANONICAL_DOC_TYPES: tuple[str, ...] = (
    "cv",
    "cover_letter",
    "diploma",
    "diploma_translation",
    "anerkennung_zab",
    "certificate",
    "zeugnis",
    "other",
)

DOC_TYPE_ALIASES: dict[str, str] = {
    "resume": "cv",
    "zab": "anerkennung_zab",
}

SKILL_LEVELS: tuple[str, ...] = ("have", "learning", "none")
LEARNING_RULE_VERSION = 1

UNCLEAR_STATUSES: tuple[str, ...] = ("pending", "resolved", "ignored")
UNCLEAR_DECISIONS: tuple[str, ...] = ("synonym", "must_trigger", "ignore")
PROFILE_MEMORY_DEFAULT = {
    "answers": {},
    "technologies": {},
    "documents": {},
    "backlog": {},
}

SKILL_NAME_ALIASES: dict[str, str] = {
    "api": "API",
    "apis": "APIs",
    "aws": "AWS",
    "azure": "Azure",
    "ci/cd": "CI/CD",
    "css": "CSS",
    "docker": "Docker",
    "fastapi": "FastAPI",
    "gcp": "GCP",
    "git": "Git",
    "github": "GitHub",
    "gitlab": "GitLab",
    "graphql": "GraphQL",
    "html": "HTML",
    "java": "Java",
    "javascript": "JavaScript",
    "kubernetes": "Kubernetes",
    "linux": "Linux",
    "mysql": "MySQL",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "postgres": "Postgres",
    "postgresql": "PostgreSQL",
    "python": "Python",
    "rest api": "REST API",
    "rest apis": "REST APIs",
    "soap": "SOAP",
    "sql": "SQL",
    "spring": "Spring",
    "spring boot": "Spring Boot",
    "typescript": "TypeScript",
}

_SEMANTIC_STOPWORDS: set[str] = {
    "active",
    "aktiv",
    "anderes",
    "authentifizierung",
    "autorisierung",
    "basierte",
    "basierten",
    "bereits",
    "branching",
    "coding",
    "das",
    "deinem",
    "deiner",
    "development",
    "entwicklungsprozesse",
    "entwicklung",
    "echten",
    "echter",
    "einsatz",
    "erfahrung",
    "framework",
    "frameworks",
    "genutzt",
    "genutztes",
    "hast",
    "hintergrund",
    "im",
    "implementiert",
    "implementierung",
    "jemals",
    "kenntnisse",
    "level",
    "moderne",
    "modernes",
    "nutzung",
    "oder",
    "offizielles",
    "offizieller",
    "praxis",
    "prozess",
    "prozesse",
    "project",
    "projekte",
    "projekten",
    "pull",
    "real",
    "reale",
    "reellen",
    "regelmaessig",
    "regelmäßig",
    "reviews",
    "selbst",
    "systeme",
    "team",
    "tools",
    "used",
    "usage",
    "verwendet",
    "verwendest",
    "work",
    "zertifikat",
    "zertifikate",
}


def normalize_doc_type(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in DOC_TYPE_ALIASES:
        raw = DOC_TYPE_ALIASES[raw]
    if raw in CANONICAL_DOC_TYPES:
        return raw
    return "other"


def normalize_skill_level(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in SKILL_LEVELS:
        return raw
    return "have"


def normalize_skill_name(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    clean = re.sub(r"\s+", " ", raw).strip().strip(",;")
    key = clean.casefold()
    aliased = SKILL_NAME_ALIASES.get(key)
    if aliased:
        return aliased
    if clean.isupper() and len(clean) <= 8 and " " not in clean:
        return clean
    if clean == clean.lower():
        words = [part.capitalize() for part in clean.split(" ") if part]
        if words:
            return " ".join(words)
    return clean


def normalize_unclear_status(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in UNCLEAR_STATUSES:
        return raw
    return "pending"


def normalize_unclear_decision(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in UNCLEAR_DECISIONS:
        return raw
    return "ignore"


def _safe_json_load(raw, default):
    text = (raw or "").strip() if isinstance(raw, str) else raw
    if text in ("", None):
        return default
    try:
        return json.loads(text) if isinstance(text, str) else text
    except JSONDecodeError:
        return default


def _safe_json_dump(payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _memory_key(kind: str, value: str) -> str:
    prefix = re.sub(r"[^a-z0-9]+", "-", str(kind or "").strip().lower()).strip("-") or "item"
    body = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")[:120] or "entry"
    return f"{prefix}:{body}"


def _semantic_subject_variants(value: str) -> list[str]:
    raw = (value or "").strip()
    if not raw:
        return []
    lowered = raw.lower()
    ascii_text = lowered.encode("ascii", "ignore").decode("ascii")
    tokens = [token for token in re.findall(r"[a-z0-9#+.]+", ascii_text) if token]
    if not tokens:
        return []
    variants: list[str] = [raw]
    filtered = [token for token in tokens if token not in _SEMANTIC_STOPWORDS and len(token) > 1]
    if filtered:
        variants.append(" ".join(filtered[:4]))
        variants.extend(filtered[:4])
    out: list[str] = []
    seen: set[str] = set()
    for item in variants:
        clean = str(item or "").strip()
        key = clean.lower()
        if not clean or key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def profile_memory_probe_keys(kind: str, text: str, *, question_id: str = "") -> list[str]:
    clean_kind = str(kind or "").strip().lower()
    if clean_kind == "confirmation":
        clean_kind = "confirm"
    keys: list[str] = []
    if question_id:
        keys.append(_memory_key("qid", question_id))
    for variant in _semantic_subject_variants(text):
        keys.append(_memory_key(clean_kind, variant))
        if clean_kind == "term":
            keys.append(_memory_key("confirm", variant))
            keys.append(_memory_key("tech", variant))
        elif clean_kind == "confirm":
            keys.append(_memory_key("term", variant))
            keys.append(_memory_key("tech", variant))
        elif clean_kind == "doc":
            keys.append(_memory_key("doc", variant))
        elif clean_kind == "backlog":
            keys.append(_memory_key("backlog", variant))
    out: list[str] = []
    seen: set[str] = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def parse_profile_memory_json(raw: str | None) -> dict:
    payload = _safe_json_load(raw, {})
    if not isinstance(payload, dict):
        payload = {}
    out = {
        "answers": payload.get("answers") if isinstance(payload.get("answers"), dict) else {},
        "technologies": payload.get("technologies") if isinstance(payload.get("technologies"), dict) else {},
        "documents": payload.get("documents") if isinstance(payload.get("documents"), dict) else {},
        "backlog": payload.get("backlog") if isinstance(payload.get("backlog"), dict) else {},
    }
    answers = dict(out["answers"])
    for row in list(answers.values()):
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "").strip().lower()
        text = str(row.get("text") or "").strip()
        status = str(row.get("status") or "").strip()
        if not kind or not text or not status:
            continue
        question_id = str(row.get("question_id") or "").strip()
        for key in profile_memory_probe_keys(kind, text, question_id=question_id):
            answers.setdefault(key, dict(row))
    out["answers"] = answers

    technologies = dict(out["technologies"])
    for row in list(technologies.values()):
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or row.get("text") or "").strip()
        status = str(row.get("status") or "").strip()
        if not name or not status:
            continue
        for variant in _semantic_subject_variants(name):
            technologies.setdefault(_memory_key("tech", variant), dict(row))
    out["technologies"] = technologies
    return out


def profile_memory_payload(profile: CandidateProfile | None) -> dict:
    if not profile:
        return parse_profile_memory_json(None)
    return parse_profile_memory_json(getattr(profile, "profile_memory_json", None))


def save_profile_memory(profile: CandidateProfile, memory: dict) -> None:
    payload = parse_profile_memory_json(_safe_json_dump(memory))
    has_data = any(payload.get(key) for key in ("answers", "technologies", "documents", "backlog"))
    profile.profile_memory_json = _safe_json_dump(payload) if has_data else None


def known_profile_answer(memory: dict, *, kind: str, text: str, question_id: str = "") -> dict:
    answers = memory.get("answers") if isinstance(memory, dict) else {}
    if not isinstance(answers, dict):
        return {}
    for key in profile_memory_probe_keys(kind, text, question_id=question_id):
        row = answers.get(key)
        if isinstance(row, dict) and str(row.get("status") or "").strip():
            return row
    return {}


def remember_profile_action(
    db,
    *,
    profile: CandidateProfile | None,
    kind: str,
    text: str,
    status: str,
    question_id: str = "",
) -> bool:
    if not profile:
        return False
    clean_kind = str(kind or "").strip().lower()
    clean_text = str(text or "").strip()
    clean_status = str(status or "").strip().lower()
    if not clean_kind or not clean_text or not clean_status:
        return False

    memory = profile_memory_payload(profile)
    now = utc_now_naive().isoformat(timespec="seconds")
    answer_row = {
        "kind": clean_kind,
        "text": clean_text,
        "status": clean_status,
        "updated_at": now,
    }
    for key in profile_memory_probe_keys(clean_kind, clean_text, question_id=question_id):
        memory["answers"][key] = {
            **answer_row,
            **({"question_id": question_id} if question_id and key.startswith("qid:") else {}),
        }

    if clean_kind == "term":
        for variant in _semantic_subject_variants(clean_text):
            memory["technologies"][_memory_key("tech", variant)] = {
                "name": clean_text,
                "status": clean_status,
                "updated_at": now,
            }
        coarse = (
            "have"
            if clean_status in {"confirmed", "project", "work", "strong_claim"}
            else "learning"
            if clean_status in {"learning", "basic"}
            else "none"
        )
        upsert_profile_skill(
            db,
            profile_id=profile.id,
            skill_name=clean_text,
            level=coarse,
        )
    elif clean_kind == "doc":
        memory["documents"][_memory_key("doc", clean_text)] = {
            "name": clean_text,
            "status": clean_status,
            "updated_at": now,
        }
    elif clean_kind == "backlog":
        memory["backlog"][_memory_key("backlog", clean_text)] = {
            "name": clean_text,
            "status": clean_status,
            "updated_at": now,
        }

    save_profile_memory(profile, memory)
    db.flush()
    return True


def load_profile_skills(db, profile_id: int) -> list[CandidateSkill]:
    return (
        db.query(CandidateSkill)
        .filter(CandidateSkill.profile_id == profile_id)
        .order_by(CandidateSkill.skill_name.asc(), CandidateSkill.id.asc())
        .all()
    )


def load_profile_projects(db, profile_id: int) -> list[CandidateProject]:
    return (
        db.query(CandidateProject)
        .filter(CandidateProject.profile_id == profile_id)
        .order_by(CandidateProject.updated_at.desc(), CandidateProject.id.desc())
        .all()
    )


def upsert_profile_skill(
    db,
    *,
    profile_id: int,
    skill_name: str,
    level: str,
) -> CandidateSkill | None:
    name = normalize_skill_name(skill_name)
    if not name:
        return None
    norm_level = normalize_skill_level(level)

    def norm_col(col):
        return func.lower(func.trim(func.coalesce(col, "")))

    row = (
        db.query(CandidateSkill)
        .filter(
            CandidateSkill.profile_id == profile_id,
            norm_col(CandidateSkill.skill_name) == name.casefold(),
        )
        .first()
    )
    if not row:
        row = CandidateSkill(
            profile_id=profile_id,
            skill_name=name,
            level=norm_level,
        )
        db.add(row)
    else:
        row.level = norm_level
    db.flush()
    return row


def structured_profile_evidence_text(db, profile: CandidateProfile | None) -> str:
    if not profile:
        return ""
    parts: list[str] = []
    scalar_fields = (
        "full_name",
        "email",
        "phone",
        "city",
        "links_text",
        "preferred_work_mode",
    )
    for field in scalar_fields:
        value = getattr(profile, field, None)
        if value and str(value).strip():
            parts.append(f"{field}: {str(value).strip()}")

    for skill in load_profile_skills(db, profile.id):
        parts.append(f"skill: {skill.skill_name} ({skill.level})")
    for project in load_profile_projects(db, profile.id):
        project_parts = [f"project: {project.title}"]
        if (project.stack_text or "").strip():
            project_parts.append(f"stack={project.stack_text.strip()}")
        if (project.result_text or "").strip():
            project_parts.append(f"result={project.result_text.strip()}")
        if (project.evidence_link or "").strip():
            project_parts.append(f"proof={project.evidence_link.strip()}")
        parts.append(" | ".join(project_parts))
    return "\n".join(parts)


def enqueue_unclear_phrases(
    db,
    *,
    phrases: Iterable[str],
    context_text: str = "",
) -> int:
    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0
    if user_id <= 0:
        return 0

    added = 0
    ctx = (context_text or "").strip()[:1000] or None
    now = utc_now_naive()
    seen_in_batch: set[str] = set()
    for raw in phrases:
        phrase = (raw or "").strip().lower()
        if len(phrase) < 2:
            continue
        if phrase in seen_in_batch:
            continue
        seen_in_batch.add(phrase)
        row = (
            db.query(CandidateUnclearPhrase)
            .filter(
                CandidateUnclearPhrase.user_id == user_id,
                CandidateUnclearPhrase.phrase == phrase,
            )
            .first()
        )
        if not row:
            row = CandidateUnclearPhrase(
                user_id=user_id,
                phrase=phrase,
                context_text=ctx,
                status="pending",
                seen_count=1,
                created_at=now,
                last_seen_at=now,
            )
            db.add(row)
            added += 1
            continue
        row.last_seen_at = now
        row.seen_count = int(row.seen_count or 0) + 1
        if not (row.context_text or "").strip() and ctx:
            row.context_text = ctx
        if (row.status or "").strip().lower() not in ("resolved", "ignored"):
            row.status = "pending"
    if added:
        db.flush()
    return added


def load_learning_overrides(db, *, rule_version: int = LEARNING_RULE_VERSION) -> tuple[list[str], dict[str, str]]:
    """
    Returns:
    - extra must-trigger phrases
    - alias->canonical map for synonym matching
    """
    must_triggers: list[str] = []
    alias_to_canon: dict[str, str] = {}

    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0
    if user_id <= 0:
        return must_triggers, alias_to_canon

    rows = (
        db.query(CandidateUnclearPhrase)
        .filter(
            CandidateUnclearPhrase.user_id == user_id,
            CandidateUnclearPhrase.status == "resolved",
            CandidateUnclearPhrase.rule_version == int(rule_version),
        )
        .all()
    )
    for row in rows:
        decision = normalize_unclear_decision(row.decision_type)
        phrase = (row.phrase or "").strip().lower()
        value = (row.decision_value or "").strip().lower()
        if not phrase:
            continue
        if decision == "must_trigger":
            must_triggers.append(phrase)
            continue
        if decision == "synonym":
            canonical = value or phrase
            alias_to_canon[phrase] = canonical
            if value:
                alias_to_canon[value] = canonical
    return must_triggers, alias_to_canon


def pending_unclear_phrases(db, *, limit: int = 50) -> list[CandidateUnclearPhrase]:
    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0
    if user_id <= 0:
        return []

    return (
        db.query(CandidateUnclearPhrase)
        .filter(
            CandidateUnclearPhrase.user_id == user_id,
            CandidateUnclearPhrase.status == "pending",
        )
        .order_by(CandidateUnclearPhrase.seen_count.desc(), CandidateUnclearPhrase.last_seen_at.desc())
        .limit(max(1, int(limit)))
        .all()
    )


def resolve_unclear_phrase(
    db,
    *,
    phrase_id: int,
    decision_type: str,
    decision_value: str = "",
    rule_version: int = LEARNING_RULE_VERSION,
    decision_source: str = "profile_ui",
    decision_author: str = "",
    decision_note: str = "",
) -> bool:
    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0
    if user_id <= 0:
        return False
    row = (
        db.query(CandidateUnclearPhrase)
        .filter(
            CandidateUnclearPhrase.id == phrase_id,
            CandidateUnclearPhrase.user_id == user_id,
        )
        .first()
    )
    if not row:
        return False
    decision = normalize_unclear_decision(decision_type)
    value = (decision_value or "").strip().lower()
    row.decision_type = decision
    row.decision_value = value or None
    row.rule_version = int(rule_version)
    row.decision_source = (decision_source or "").strip()[:64] or None
    row.decision_author = (decision_author or "").strip()[:128] or None
    row.decision_note = (decision_note or "").strip() or None
    row.status = "ignored" if decision == "ignore" else "resolved"
    row.resolved_at = utc_now_naive()
    db.flush()
    return True


def group_documents_by_type(doc_rows) -> dict[str, list]:
    grouped: dict[str, list] = defaultdict(list)
    for row in doc_rows:
        grouped[normalize_doc_type(getattr(row, "doc_type", ""))].append(row)
    return grouped
