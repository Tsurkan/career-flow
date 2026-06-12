from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import CandidateProfile, User


DEFAULT_TEST_DB_URL = "postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/careerflow_test"
_SCHEMA_LOCK_ID = 774_271_001


def _default_test_db_url() -> str:
    return str(os.getenv("JOBHUNT_DATABASE_URL") or DEFAULT_TEST_DB_URL).strip()


def _create_schema_with_lock(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _SCHEMA_LOCK_ID})
        Base.metadata.create_all(bind=conn)


def build_test_sessionmaker(db_url: str | None = None):
    return build_test_sessionmaker_with_engine_options(db_url=db_url)


def build_test_sessionmaker_with_engine_options(
    db_url: str | None = None,
    **engine_options,
):
    db_url = db_url or _default_test_db_url()
    engine = create_engine(db_url, **engine_options)
    _create_schema_with_lock(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, Session


def create_test_user_profile(db, **profile_fields):
    user = User(
        name=str(profile_fields.pop("user_name", "Test User") or "Test User"),
        jobcenter_aktenzeichen=profile_fields.pop("user_aktenzeichen", "test-az"),
        is_active=1,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    profile = CandidateProfile(user_id=user.id, **profile_fields)
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return user, profile
