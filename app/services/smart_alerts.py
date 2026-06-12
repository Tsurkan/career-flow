from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import func

from app.models import Job, SourceRunHistory
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id


def _active_user_id(db) -> int | None:
    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0
    return user_id if user_id > 0 else None


def _build_ingest_cycles(
    db,
    *,
    user_id: int | None,
    gap_minutes: int = 10,
    max_rows: int = 500,
) -> list[dict]:
    query = db.query(SourceRunHistory.finished_at).filter(
        SourceRunHistory.ok == 1,
        SourceRunHistory.finished_at.isnot(None),
    )
    if user_id is not None:
        query = query.filter(SourceRunHistory.user_id == user_id)
    rows = query.order_by(SourceRunHistory.finished_at.desc()).limit(max_rows).all()
    times = sorted([ts for (ts,) in rows if ts])
    if not times:
        return []

    gap_seconds = int(gap_minutes) * 60
    buckets: list[list[datetime]] = []
    current: list[datetime] = [times[0]]
    for ts in times[1:]:
        if int((ts - current[-1]).total_seconds()) <= gap_seconds:
            current.append(ts)
        else:
            buckets.append(current)
            current = [ts]
    buckets.append(current)

    out: list[dict] = []
    for bucket in buckets:
        out.append(
            {
                "start": bucket[0],
                "end": bucket[-1],
                "runs": len(bucket),
            }
        )
    return out


def build_smart_alerts(
    db,
    base_query,
    *,
    format_dt: Callable[[datetime | None], str],
) -> dict:
    cycles = _build_ingest_cycles(db, user_id=_active_user_id(db))
    if cycles:
        last_cycle = cycles[-1]
        window_end = last_cycle["end"]
    else:
        window_end = utc_now_naive()

    if len(cycles) >= 2:
        window_start = cycles[-2]["end"]
        window_kind = "since_prev_cycle"
    else:
        min_seen = base_query.with_entities(func.min(Job.first_seen_at)).scalar()
        if min_seen:
            window_start = min_seen - timedelta(seconds=1)
            window_kind = "since_first_seen"
        else:
            window_start = window_end - timedelta(days=1)
            window_kind = "last_24h"

    new_q = base_query.filter(
        Job.first_seen_at.isnot(None),
        Job.first_seen_at > window_start,
        Job.first_seen_at <= window_end,
    )
    new_total = int(new_q.count() or 0)
    remote_total = int(new_q.filter(Job.is_remote == 1).count() or 0)
    remote_pct = int(round((remote_total * 100.0) / new_total)) if new_total > 0 else 0

    top_companies_raw = (
        new_q.with_entities(Job.company_name, func.count(Job.id).label("cnt"))
        .filter(Job.company_name.isnot(None))
        .group_by(Job.company_name)
        .order_by(func.count(Job.id).desc(), Job.company_name.asc())
        .limit(3)
        .all()
    )
    top_sources_raw = (
        new_q.with_entities(Job.source, func.count(Job.id).label("cnt"))
        .filter(Job.source.isnot(None))
        .group_by(Job.source)
        .order_by(func.count(Job.id).desc(), Job.source.asc())
        .limit(3)
        .all()
    )

    return {
        "window_start": format_dt(window_start),
        "window_end": format_dt(window_end),
        "window_kind": window_kind,
        "new_total": new_total,
        "remote_total": remote_total,
        "remote_pct": remote_pct,
        "top_companies": [
            {"name": name or "", "count": int(cnt or 0)}
            for name, cnt in top_companies_raw
            if (name or "").strip()
        ],
        "top_sources": [
            {"source": src or "", "count": int(cnt or 0)}
            for src, cnt in top_sources_raw
            if (src or "").strip()
        ],
    }
