from __future__ import annotations

from typing import Optional

from flask import has_request_context, session

from app.models import CandidateProfile, User
from app.services.ingest_runtime_context import get_current_ingest_user_id


DEFAULT_PRIMARY_NAME = "Candidate User"
DEFAULT_PRIMARY_AKTENZEICHEN = "DEMO-CASE-001"
DEFAULT_SECONDARY_NAME = "Second User"
DEFAULT_SECONDARY_AKTENZEICHEN = "DEMO-CASE-002"
SESSION_ACTIVE_USER_KEY = "active_user_id"


def _clean(value: str | None) -> str:
    return str(value or "").strip()


def list_users(db) -> list[User]:
    return db.query(User).order_by(User.id.asc()).all()


def _session_active_user_id() -> int | None:
    if not has_request_context():
        return None
    try:
        raw = session.get(SESSION_ACTIVE_USER_KEY)
    except Exception:
        return None
    if raw is None:
        return None
    try:
        parsed = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _save_session_active_user_id(user_id: int) -> None:
    if not has_request_context():
        return
    try:
        session[SESSION_ACTIVE_USER_KEY] = int(user_id)
    except Exception:
        return


def _first_user(db) -> Optional[User]:
    return db.query(User).order_by(User.id.asc()).first()


def _database_active_user(db) -> Optional[User]:
    return db.query(User).filter(User.is_active == 1).order_by(User.id.asc()).first()


def get_active_user(db) -> Optional[User]:
    ensure_default_users(db)
    ingest_user_id = get_current_ingest_user_id()
    if ingest_user_id is not None:
        row = db.query(User).filter(User.id == ingest_user_id).first()
        if row:
            return row
    session_user_id = _session_active_user_id()
    if session_user_id is not None:
        row = db.query(User).filter(User.id == session_user_id).first()
        if row:
            return row
    db_active = _database_active_user(db)
    if db_active:
        _save_session_active_user_id(int(db_active.id))
        return db_active
    first = _first_user(db)
    if not first:
        return None
    _save_session_active_user_id(int(first.id))
    return first


def get_active_user_id(db) -> Optional[int]:
    active = get_active_user(db)
    if not active:
        return None
    try:
        return int(active.id)
    except (TypeError, ValueError):
        return None


def set_active_user(db, user_id: int) -> bool:
    target = db.query(User).filter(User.id == int(user_id)).first()
    if not target:
        return False
    db.query(User).filter(User.id != int(target.id), User.is_active != 0).update(
        {User.is_active: 0},
        synchronize_session=False,
    )
    if int(target.is_active or 0) != 1:
        target.is_active = 1
    db.commit()
    _save_session_active_user_id(int(target.id))
    return True


def ensure_default_users(db) -> None:
    users = list_users(db)
    if not users:
        primary = User(
            name=DEFAULT_PRIMARY_NAME,
            jobcenter_aktenzeichen=DEFAULT_PRIMARY_AKTENZEICHEN,
            is_active=1,
        )
        secondary = User(
            name=DEFAULT_SECONDARY_NAME,
            jobcenter_aktenzeichen=DEFAULT_SECONDARY_AKTENZEICHEN,
            is_active=0,
        )
        db.add(primary)
        db.add(secondary)
        db.commit()


def get_or_create_profile_for_user(db, user: User) -> CandidateProfile:
    profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == user.id).first()
    if profile:
        return profile
    profile = CandidateProfile(
        user_id=user.id,
        full_name=_clean(getattr(user, "name", "")) or None,
        jobcenter_aktenzeichen=_clean(getattr(user, "jobcenter_aktenzeichen", "")) or None,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


def get_or_create_profile_for_active_user(db) -> CandidateProfile:
    ensure_default_users(db)
    user = get_active_user(db)
    if not user:
        user = User(
            name=DEFAULT_PRIMARY_NAME,
            jobcenter_aktenzeichen=DEFAULT_PRIMARY_AKTENZEICHEN,
            is_active=1,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return get_or_create_profile_for_user(db, user)


def sync_active_user_from_profile(db, profile: CandidateProfile) -> None:
    user = db.query(User).filter(User.id == int(getattr(profile, "user_id", 0) or 0)).first()
    if not user:
        return
    profile_name = _clean(getattr(profile, "full_name", ""))
    profile_az = _clean(getattr(profile, "jobcenter_aktenzeichen", ""))
    if profile_name and profile_name != _clean(getattr(user, "name", "")):
        user.name = profile_name
    if profile_az and profile_az != _clean(getattr(user, "jobcenter_aktenzeichen", "")):
        user.jobcenter_aktenzeichen = profile_az
