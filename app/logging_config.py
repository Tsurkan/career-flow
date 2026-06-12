from __future__ import annotations

import logging
import sys
import time
from logging.handlers import RotatingFileHandler

from app.config import settings


_HANDLER_NAME = "jobhunt_file"
_CONSOLE_HANDLER_NAME = "jobhunt_console"
_STRUCTURED_FIELDS = ("source", "run_id", "job_id", "stage", "error_code")


class StructuredContextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        parts: list[str] = []
        for key in _STRUCTURED_FIELDS:
            value = str(getattr(record, key, "") or "").strip()
            if not value:
                continue
            parts.append(f"{key}={value}")
        if not parts:
            return rendered
        return f"{rendered} {' '.join(parts)}"


def _log_level(name: str, default: int) -> int:
    level_name = str(name or "").strip().upper()
    return int(getattr(logging, level_name, default))


def cleanup_old_logs() -> None:
    if not bool(settings.log_cleanup_enabled):
        return
    retention_days = int(settings.log_retention_days or 0)
    if retention_days <= 0:
        return

    log_file = settings.log_file
    log_dir = log_file.parent
    if not log_dir.exists():
        return

    cutoff = time.time() - (retention_days * 24 * 60 * 60)
    prefix = log_file.name + "."
    for candidate in log_dir.iterdir():
        if not candidate.is_file():
            continue
        if candidate.name == log_file.name:
            continue
        if not (candidate.name.startswith(prefix) or candidate.suffix.lower() == ".log"):
            continue
        try:
            if candidate.stat().st_mtime < cutoff:
                candidate.unlink()
        except OSError:
            logging.getLogger(__name__).exception("Failed to remove old log file %s", candidate)


def configure_logging() -> None:
    level = _log_level(settings.log_level, logging.INFO)
    console_level = _log_level(settings.console_log_level, logging.INFO)
    root = logging.getLogger()
    root.setLevel(min(level, console_level))

    has_file_handler = False
    has_console_handler = False
    for handler in root.handlers:
        handler_name = getattr(handler, "name", "")
        if handler_name == _HANDLER_NAME:
            handler.setLevel(level)
            has_file_handler = True
        elif handler_name == _CONSOLE_HANDLER_NAME:
            handler.setLevel(console_level)
            has_console_handler = True

    log_file = settings.log_file
    log_file.parent.mkdir(parents=True, exist_ok=True)

    if not has_file_handler:
        handler = RotatingFileHandler(
            log_file,
            maxBytes=max(100_000, int(settings.log_max_bytes or 2_000_000)),
            backupCount=max(1, int(settings.log_backup_count or 5)),
            encoding="utf-8",
        )
        handler.name = _HANDLER_NAME
        handler.setLevel(level)
        handler.setFormatter(
            StructuredContextFormatter(
                "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"
            )
        )
        root.addHandler(handler)

    if not has_console_handler:
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.name = _CONSOLE_HANDLER_NAME
        console_handler.setLevel(console_level)
        console_handler.setFormatter(StructuredContextFormatter("%(message)s"))
        root.addHandler(console_handler)

    cleanup_old_logs()
