from __future__ import annotations

import re
from typing import Any

from app.models import CompanyAlias, CompanyProfile, Job
from app.services.company_identity import normalize_company_key
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id
from app.services.user_jobs import is_job_assigned_to_active_user


def _compact_text(value: str | None, *, limit: int) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", str(value or "")).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit].strip()


def _alias_names_from_text(value: str | None) -> list[str]:
    parts = re.split(r"[\n;,]+", str(value or ""))
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        name = _compact_text(part, limit=255)
        key = normalize_company_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def _profile_for_key(db, *, user_id: int, key: str) -> CompanyProfile | None:
    if not key:
        return None
    alias = (
        db.query(CompanyAlias)
        .filter(CompanyAlias.user_id == user_id, CompanyAlias.alias_key == key)
        .order_by(CompanyAlias.id.desc())
        .first()
    )
    if alias:
        return db.query(CompanyProfile).filter(CompanyProfile.id == alias.profile_id, CompanyProfile.user_id == user_id).first()
    return (
        db.query(CompanyProfile)
        .filter(CompanyProfile.user_id == user_id, CompanyProfile.canonical_key == key)
        .order_by(CompanyProfile.id.desc())
        .first()
    )


def _profile_aliases(db, *, profile_id: int, user_id: int) -> list[CompanyAlias]:
    return (
        db.query(CompanyAlias)
        .filter(CompanyAlias.profile_id == profile_id, CompanyAlias.user_id == user_id)
        .order_by(CompanyAlias.alias_name.asc(), CompanyAlias.id.asc())
        .all()
    )


def company_profile_keys_for_name(
    db,
    *,
    company_name: str | None,
    user_id: int | None = None,
) -> set[str]:
    uid = int(user_id if user_id is not None else get_active_user_id(db) or 0)
    key = normalize_company_key(company_name)
    if uid <= 0 or not key:
        return set()
    profile = _profile_for_key(db, user_id=uid, key=key)
    keys = {key}
    if not profile:
        return keys
    keys.add(str(profile.canonical_key or "").strip())
    for alias in _profile_aliases(db, profile_id=int(profile.id), user_id=uid):
        alias_key = str(alias.alias_key or "").strip()
        if alias_key:
            keys.add(alias_key)
    keys.discard("")
    return keys


def load_company_profile_payload(
    db,
    *,
    company_name: str | None,
    user_id: int | None = None,
) -> dict[str, Any]:
    uid = int(user_id if user_id is not None else get_active_user_id(db) or 0)
    key = normalize_company_key(company_name)
    profile = _profile_for_key(db, user_id=uid, key=key) if uid > 0 and key else None
    aliases = _profile_aliases(db, profile_id=int(profile.id), user_id=uid) if profile else []
    alias_names = [str(alias.alias_name or "").strip() for alias in aliases if str(alias.alias_name or "").strip()]
    return {
        "profile_id": int(profile.id) if profile else 0,
        "canonical_name": str(getattr(profile, "canonical_name", "") or company_name or "").strip(),
        "notes": str(getattr(profile, "notes", "") or ""),
        "aliases": alias_names,
        "aliases_text": "\n".join(alias_names),
    }


def save_company_profile_for_job(
    db,
    *,
    job_id: int,
    notes: str | None,
    aliases_text: str | None,
) -> tuple[CompanyProfile | None, str | None]:
    job = db.query(Job).filter(Job.id == int(job_id)).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=int(job_id)):
        return None, "job_not_found"
    user_id = int(get_active_user_id(db) or 0)
    if user_id <= 0:
        return None, "job_not_found"

    company_name = _compact_text(job.company_name, limit=255)
    company_key = normalize_company_key(company_name)
    if not company_key:
        return None, "company_empty"

    profile = _profile_for_key(db, user_id=user_id, key=company_key)
    now = utc_now_naive()
    if profile is None:
        profile = CompanyProfile(
            user_id=user_id,
            canonical_name=company_name,
            canonical_key=company_key,
            created_at=now,
            updated_at=now,
        )
        db.add(profile)
        db.flush()

    profile.notes = _compact_text(notes, limit=4000) or None
    profile.updated_at = now

    desired_names = [company_name, str(profile.canonical_name or "").strip(), *_alias_names_from_text(aliases_text)]
    desired: dict[str, str] = {}
    for name in desired_names:
        alias_name = _compact_text(name, limit=255)
        alias_key = normalize_company_key(alias_name)
        if alias_key and alias_key not in desired:
            desired[alias_key] = alias_name

    for alias_key, alias_name in desired.items():
        existing = (
            db.query(CompanyAlias)
            .filter(CompanyAlias.user_id == user_id, CompanyAlias.alias_key == alias_key)
            .order_by(CompanyAlias.id.desc())
            .first()
        )
        if existing and int(existing.profile_id) != int(profile.id):
            return None, "alias_conflict"
        if existing:
            existing.alias_name = alias_name
            continue
        db.add(
            CompanyAlias(
                user_id=user_id,
                profile_id=int(profile.id),
                alias_name=alias_name,
                alias_key=alias_key,
                created_at=now,
            )
        )

    for alias in _profile_aliases(db, profile_id=int(profile.id), user_id=user_id):
        if str(alias.alias_key or "").strip() not in desired:
            db.delete(alias)

    return profile, None
