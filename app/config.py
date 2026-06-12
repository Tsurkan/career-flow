import os
from dataclasses import dataclass
from pathlib import Path


_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_local_env(path: Path) -> None:
    """
    Lightweight .env loader (no extra dependency).
    Existing process env vars have priority over .env values.
    """
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return

    for raw in lines:
        line = (raw or "").strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        current = os.environ.get(key)
        if current is None or str(current).strip() == "":
            os.environ[key] = value


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return str(value).strip()


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(str(value).strip())
    except Exception:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "y", "on"):
        return True
    if s in ("0", "false", "no", "n", "off"):
        return False
    return default


def _env_path(name: str, default: Path, *, base_dir: Path) -> Path:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    value = str(raw).strip()
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (base_dir / path)
    return path


_load_local_env(_PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    # Paths
    project_root: Path = _PROJECT_ROOT
    data_dir: Path = project_root / "data"
    # Required explicit database URL, e.g.
    # postgresql+psycopg://user:pass@127.0.0.1:5433/jobhunt
    database_url: str = _env_str("JOBHUNT_DATABASE_URL", "")

    # Defaults
    host: str = _env_str("JOBHUNT_HOST", "127.0.0.1")
    port: int = _env_int("JOBHUNT_PORT", 8000)
    debug: bool = _env_bool("JOBHUNT_DEBUG", False)
    flask_secret_key: str = _env_str(
        "JOBHUNT_FLASK_SECRET_KEY",
        "jobhunt-dev-secret-key-change-me",
    )
    security_mode: str = _env_str("JOBHUNT_SECURITY_MODE", "local").lower()
    csrf_enabled: bool = _env_bool("JOBHUNT_CSRF_ENABLED", False)
    session_cookie_secure: bool = _env_bool("JOBHUNT_SESSION_COOKIE_SECURE", False)
    basic_auth_username: str = _env_str("JOBHUNT_BASIC_AUTH_USERNAME", "")
    basic_auth_password: str = _env_str("JOBHUNT_BASIC_AUTH_PASSWORD", "")
    max_content_length: int = _env_int("JOBHUNT_MAX_CONTENT_LENGTH", 16 * 1024 * 1024)
    max_form_memory_size: int = _env_int("JOBHUNT_MAX_FORM_MEMORY_SIZE", 1 * 1024 * 1024)
    max_form_parts: int = _env_int("JOBHUNT_MAX_FORM_PARTS", 200)
    max_pdf_upload_bytes: int = _env_int("JOBHUNT_MAX_PDF_UPLOAD_BYTES", 10 * 1024 * 1024)
    ingest_max_workers: int = _env_int("JOBHUNT_INGEST_MAX_WORKERS", 4)
    # Display timezone for UI (IANA name). If empty, system local timezone is used.
    timezone: str = _env_str("JOBHUNT_TIMEZONE", "Europe/Berlin")
    log_file: Path = _env_path(
        "JOBHUNT_LOG_FILE",
        data_dir / "jobhunt.log",
        base_dir=project_root,
    )
    log_level: str = _env_str("JOBHUNT_LOG_LEVEL", "INFO")
    console_log_level: str = _env_str("JOBHUNT_CONSOLE_LOG_LEVEL", "INFO")
    log_max_bytes: int = _env_int("JOBHUNT_LOG_MAX_BYTES", 2_000_000)
    log_backup_count: int = _env_int("JOBHUNT_LOG_BACKUP_COUNT", 5)
    log_retention_days: int = _env_int("JOBHUNT_LOG_RETENTION_DAYS", 14)
    log_cleanup_enabled: bool = _env_bool("JOBHUNT_LOG_CLEANUP_ENABLED", True)

    # Jobs visibility
    deleted_hide_days: int = _env_int("JOBHUNT_DELETED_HIDE_DAYS", 30)
    inactive_hide_days: int = _env_int("JOBHUNT_INACTIVE_HIDE_DAYS", 30)
    jobs_query_telemetry_enabled: bool = _env_bool(
        "JOBHUNT_JOBS_QUERY_TELEMETRY_ENABLED", True
    )
    jobs_query_slow_ms: int = _env_int("JOBHUNT_JOBS_QUERY_SLOW_MS", 400)
    job_cleanup_enabled: bool = _env_bool("JOBHUNT_JOB_CLEANUP_ENABLED", True)
    job_cleanup_deleted_days: int = _env_int("JOBHUNT_JOB_CLEANUP_DELETED_DAYS", 14)
    job_cleanup_hidden_days: int = _env_int("JOBHUNT_JOB_CLEANUP_HIDDEN_DAYS", 60)
    job_cleanup_unavailable_days: int = _env_int("JOBHUNT_JOB_CLEANUP_UNAVAILABLE_DAYS", 30)
    job_cleanup_inactive_days: int = _env_int("JOBHUNT_JOB_CLEANUP_INACTIVE_DAYS", 30)
    job_cleanup_interval_hours: int = _env_int("JOBHUNT_JOB_CLEANUP_INTERVAL_HOURS", 24)
    job_cleanup_batch_size: int = _env_int("JOBHUNT_JOB_CLEANUP_BATCH_SIZE", 500)

    # Heuristic filters and role markers (can be tuned per profile later)
    exclude_terms: tuple[str, ...] = (
        "sap",
        "abap",
        "s/4hana",
        "bw",
        "fi/co",
        "hcm",
        "ausbildung",
        "azubi",
        "werkstudent",
        "praktikum",
        "duales studium",
    )
    exclude_partial_terms: tuple[str, ...] = ()
    score_bonus_terms: tuple[str, ...] = (
        "java:10",
        "python:10",
        "spring:10",
        "spring boot:10",
        "fastapi:8",
        "django:8",
        "sql:6",
        "postgres:6",
        "mysql:6",
        "docker:5",
        "kubernetes:3",
        "k8s:3",
    )
    score_penalty_terms: tuple[str, ...] = (
        "senior:-20",
        "lead:-20",
        "principal:-20",
        "staff:-20",
        "sap:-50",
        "abap:-50",
        "s/4hana:-50",
        "bw:-50",
        "fi/co:-50",
        "hcm:-50",
        "ausbildung:-50",
        "azubi:-50",
        "werkstudent:-50",
        "praktikum:-50",
        "duales studium:-50",
    )

    # BA Jobsuche technical defaults
    ba_api_base: str = _env_str(
        "BA_API_BASE",
        "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs",
    )
    ba_page_size: int = _env_int("JOBHUNT_BA_PAGE_SIZE", 25)
    ba_max_days: int = _env_int("JOBHUNT_BA_MAX_DAYS", 100)  # max allowed by API
    ba_full_scan_interval_days: int = _env_int("JOBHUNT_BA_FULL_SCAN_INTERVAL_DAYS", 7)

    # Jooble API technical defaults
    jooble_api_key: str = _env_str("JOOBLE_API_KEY", "")
    jooble_api_base: str = _env_str("JOOBLE_API_BASE", "https://de.jooble.org/api")
    jooble_page_size: int = 50
    # 0 means follow pages until the source returns no next page / no results.
    jooble_max_pages: int = _env_int("JOBHUNT_JOOBLE_MAX_PAGES", 0)

    # Arbeitnow API technical defaults
    arbeitnow_api_base: str = _env_str(
        "ARBEITNOW_API_BASE",
        "https://www.arbeitnow.com/api/job-board-api",
    )
    arbeitnow_page_size: int = 50
    # 0 means follow pages until the source returns no next page / no results.
    arbeitnow_max_pages: int = _env_int("JOBHUNT_ARBEITNOW_MAX_PAGES", 0)
    kleinanzeigen_uncounted_page_limit: int = _env_int(
        "JOBHUNT_KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT",
        100,
    )

    # Kleinanzeigen parser defaults
    kleinanzeigen_base_url: str = _env_str("KLEINANZEIGEN_BASE", "https://www.kleinanzeigen.de:443")
    kleinanzeigen_cities_file: Path = _env_path(
        "KLEINANZEIGEN_CITIES_FILE",
        data_dir / "kleinanzeigen_city_codes.json",
        base_dir=project_root,
    )

    # Gmail digest ingestion technical defaults
    gmail_max_messages: int = 50

settings = Settings()
