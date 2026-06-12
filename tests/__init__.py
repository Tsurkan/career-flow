import atexit
import os
from urllib.parse import urlparse, urlunparse

import psycopg
from psycopg import errors as psycopg_errors
from app.services.test_db_guard import is_safe_test_postgres_url


_TRUE_VALUES = {"1", "true", "yes", "on"}
_allow_unsafe_postgres = (
    str(os.getenv("JOBHUNT_TEST_ALLOW_UNSAFE_POSTGRES", "")).strip().lower() in _TRUE_VALUES
)
_DEFAULT_TEST_POSTGRES_URL = "postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/careerflow_test"
_RESET_LOCK_ID = 774_271_000


def _process_isolated_postgres_url(url: str) -> str:
    if str(os.getenv("JOBHUNT_TEST_ISOLATE_DB_PER_PROCESS", "1")).strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return url
    parsed = urlparse(url)
    dbname = (parsed.path or "").lstrip("/")
    if not dbname:
        return url
    isolated_dbname = f"{dbname}_{os.getpid()}"
    return urlunparse(parsed._replace(path=f"/{isolated_dbname}"))


base_postgres_url = str(
    os.getenv("JOBHUNT_TEST_POSTGRES_URL")
    or _DEFAULT_TEST_POSTGRES_URL
).strip()
postgres_url = _process_isolated_postgres_url(base_postgres_url)
_is_process_isolated_database = postgres_url != base_postgres_url
if not postgres_url.startswith("postgresql"):
    raise RuntimeError("Tests require JOBHUNT_TEST_POSTGRES_URL with a postgresql URL.")
if not _allow_unsafe_postgres and not is_safe_test_postgres_url(postgres_url):
    raise RuntimeError(
        "Refusing potentially unsafe PostgreSQL test URL. "
        "Use local/container host and DB name containing 'test', "
        "or set JOBHUNT_TEST_ALLOW_UNSAFE_POSTGRES=1 explicitly."
    )
os.environ["JOBHUNT_DATABASE_URL"] = postgres_url
os.environ.setdefault("JOBHUNT_DB_INIT_STRATEGY", "create_all")


def _reset_test_postgres_database(url: str) -> None:
    parsed = urlparse(url)
    dbname = (parsed.path or "").lstrip("/")
    if not dbname:
        raise RuntimeError("Test PostgreSQL URL must include database name.")
    admin_db = "postgres"
    base_kwargs = {
        "host": parsed.hostname or "127.0.0.1",
        "port": int(parsed.port or 5432),
        "user": parsed.username or "",
        "password": parsed.password or "",
        "dbname": admin_db,
    }
    # Keep autocommit because CREATE/DROP DATABASE are not allowed inside tx.
    with psycopg.connect(**base_kwargs, autocommit=True) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SELECT pg_advisory_lock(%s)", (_RESET_LOCK_ID,))
                cur.execute(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = %s
                      AND pid <> pg_backend_pid()
                    """,
                    (dbname,),
                )
                cur.execute(f'DROP DATABASE IF EXISTS "{dbname}"')
                try:
                    cur.execute(f'CREATE DATABASE "{dbname}"')
                except psycopg_errors.UniqueViolation:
                    # Another concurrent test process might recreate it first.
                    pass
            finally:
                cur.execute("SELECT pg_advisory_unlock(%s)", (_RESET_LOCK_ID,))


def _drop_test_postgres_database(url: str) -> None:
    parsed = urlparse(url)
    dbname = (parsed.path or "").lstrip("/")
    if not dbname:
        return
    base_kwargs = {
        "host": parsed.hostname or "127.0.0.1",
        "port": int(parsed.port or 5432),
        "user": parsed.username or "",
        "password": parsed.password or "",
        "dbname": "postgres",
    }
    try:
        with psycopg.connect(**base_kwargs, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_lock(%s)", (_RESET_LOCK_ID,))
                try:
                    cur.execute(
                        """
                        SELECT pg_terminate_backend(pid)
                        FROM pg_stat_activity
                        WHERE datname = %s
                          AND pid <> pg_backend_pid()
                        """,
                        (dbname,),
                    )
                    cur.execute(f'DROP DATABASE IF EXISTS "{dbname}"')
                finally:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (_RESET_LOCK_ID,))
    except Exception:
        pass


_reset_test_postgres_database(postgres_url)
if _is_process_isolated_database:
    atexit.register(_drop_test_postgres_database, postgres_url)
