from __future__ import annotations

import logging

from app.config import settings


LOGGER = logging.getLogger(__name__)


def log_jobs_query_telemetry(
    event: str,
    *,
    duration_ms: int,
    total_rows: int | None = None,
    page_rows: int | None = None,
    page: int | None = None,
    sort_by: str = "",
    source_filters_count: int = 0,
    search_text: str = "",
) -> None:
    if not bool(settings.jobs_query_telemetry_enabled):
        return

    threshold = max(1, int(settings.jobs_query_slow_ms or 400))
    level = logging.WARNING if int(duration_ms) >= threshold else logging.INFO

    LOGGER.log(
        level,
        (
            "jobs_query event=%s duration_ms=%s total_rows=%s "
            "page_rows=%s page=%s sort=%s source_filters=%s q_len=%s"
        ),
        str(event or "").strip() or "unknown",
        int(duration_ms),
        int(total_rows) if total_rows is not None else None,
        int(page_rows) if page_rows is not None else None,
        int(page) if page is not None else None,
        str(sort_by or "").strip(),
        int(source_filters_count or 0),
        len(str(search_text or "").strip()),
    )
