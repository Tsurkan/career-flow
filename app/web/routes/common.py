from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from flask import redirect, request, url_for

from app.config import settings
from app.services.time_utils import format_date_de, format_dt_de_time, utc_now_naive


def _deleted_cutoff() -> datetime:
    return utc_now_naive() - timedelta(days=settings.deleted_hide_days)


def _inactive_cutoff() -> datetime:
    return utc_now_naive() - timedelta(days=settings.inactive_hide_days)


def _fmt_date_de(dt: Optional[datetime]) -> str:
    return format_date_de(dt)


def _fmt_dt_de_time(dt: Optional[datetime]) -> str:
    return format_dt_de_time(dt)


def _parse_date_yyyy_mm_dd(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def _safe_back_url(url: Optional[str]) -> str:
    if not url:
        return url_for("jobs_list")
    try:
        parsed = urlparse(url)
    except ValueError:
        parsed = None
    if parsed and parsed.scheme in ("http", "https"):
        if parsed.netloc == request.host:
            path = parsed.path or "/"
            if parsed.query:
                path = f"{path}?{parsed.query}"
            return path
        return url_for("jobs_list")
    if url.startswith("/") and not url.startswith("//"):
        return url
    return url_for("jobs_list")


def _redirect_next(default_endpoint: str = "jobs_list"):
    next_url = request.form.get("next") or request.args.get("next")
    if next_url:
        return redirect(_safe_back_url(next_url))
    return redirect(url_for(default_endpoint))


ERGEBNIS_ACTION_MAP = {
    "reply": "reply",
    "interview": "interview",
    "offer": "offer",
    "rejected": "rejected",
}


def _get_reports_dir() -> Path:
    reports_dir = settings.data_dir / "jobcenter_reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    return reports_dir
