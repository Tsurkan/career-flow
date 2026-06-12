from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy import text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


def get_database_url() -> str:
    raw = (settings.database_url or "").strip()
    if not raw:
        raise RuntimeError(
            "JOBHUNT_DATABASE_URL is required and must point to PostgreSQL "
            "(e.g. postgresql+psycopg://...)."
        )
    if not raw.startswith("postgresql"):
        raise RuntimeError(
            "Only PostgreSQL is supported at runtime. "
            f"Expected postgresql URL in JOBHUNT_DATABASE_URL, got: {raw!r}"
        )
    return raw


_database_url = get_database_url()
engine = create_engine(
    _database_url,
    pool_pre_ping=True,
)


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
_CREATE_ALL_LOCK_ID = 774_271_001


def _create_all_with_lock() -> None:
    with engine.begin() as conn:
        if engine.url.drivername.startswith("postgresql"):
            conn.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _CREATE_ALL_LOCK_ID})
        Base.metadata.create_all(bind=conn)


def init_db() -> None:
    """Initialize PostgreSQL schema using configured strategy."""
    strategy = str(os.getenv("JOBHUNT_DB_INIT_STRATEGY", "migrations") or "migrations").strip().lower()
    if strategy == "create_all":
        from . import models  # noqa: F401

        _create_all_with_lock()
        return
    if strategy != "migrations":
        raise RuntimeError(f"Unsupported JOBHUNT_DB_INIT_STRATEGY: {strategy!r}")
    _run_postgres_migrations()


def _run_postgres_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    alembic_ini = settings.project_root / "alembic.ini"
    if not alembic_ini.exists():
        raise RuntimeError(f"Alembic config not found: {alembic_ini}")

    config = Config(str(alembic_ini))
    config.set_main_option("script_location", str(settings.project_root / "migrations"))
    config.set_main_option("sqlalchemy.url", get_database_url())
    os.environ["JOBHUNT_ALEMBIC_RUNTIME"] = "1"
    try:
        command.upgrade(config, "head")
    finally:
        os.environ.pop("JOBHUNT_ALEMBIC_RUNTIME", None)
