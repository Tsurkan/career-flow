from __future__ import annotations

from urllib.parse import urlparse


_SAFE_TEST_POSTGRES_HOSTS = {
    "127.0.0.1",
    "localhost",
    "::1",
    "postgres",
    "careerflow-postgres",
}


def is_safe_test_postgres_url(url: str) -> bool:
    text = str(url or "").strip()
    if not text:
        return False
    try:
        parsed = urlparse(text)
    except ValueError:
        return False

    scheme = (parsed.scheme or "").lower()
    if not scheme.startswith("postgresql"):
        return False

    host = (parsed.hostname or "").strip().lower()
    db_name = (parsed.path or "").strip().lstrip("/").split("/", 1)[0].lower()

    if host not in _SAFE_TEST_POSTGRES_HOSTS:
        return False
    if not db_name:
        return False
    if "test" not in db_name:
        return False
    return True
