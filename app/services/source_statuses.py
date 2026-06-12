from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models import Job, SourceRun, UserJob
from app.services.source_catalog import KNOWN_INGEST_SOURCES
from app.services.ingest_jobs import get_active_ingest_sources
from app.services.source_run_state import load_source_cursor
from app.services.time_utils import format_dt_de_time_sec, utc_now_naive
from app.services.user_context import get_active_user_id


RUNNING_STALE_SECONDS = 3 * 60
ACTIVE_PROGRESS_STALE_SECONDS = 60


def _quality_top_missing_from_rates(raw_rates: object, limit: int = 2) -> str:
    if not isinstance(raw_rates, dict):
        return ""

    items: list[tuple[str, int]] = []
    for key, value in raw_rates.items():
        try:
            rate = int(value)
        except (TypeError, ValueError):
            continue
        if rate <= 0:
            continue
        items.append((str(key), rate))
    if not items:
        return ""

    items.sort(key=lambda x: (-x[1], x[0]))
    label_map = {
        "description_any": "description",
        "location_or_city": "location/city",
        "company_city": "city",
        "location_text": "location",
        "external_id": "external_id",
        "published_at": "published_at",
        "tags_any": "tags",
        "url": "url",
        "title": "title",
        "company_name": "company",
        "source": "source",
        "is_remote": "is_remote",
    }
    chunks: list[str] = []
    for key, rate in items[: max(1, int(limit or 2))]:
        label = label_map.get(key, key)
        chunks.append(f"{label} {rate}%")
    return ", ".join(chunks)


def _parse_iso_naive(raw: object) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _source_is_running(
    sr: SourceRun | None,
    cursor: dict | None,
    now: datetime,
    *,
    runner_active: bool = False,
) -> bool:
    if runner_active:
        return True
    if sr is None or sr.last_run_at is None:
        return False
    active_progress = (
        cursor.get("active_progress")
        if isinstance(cursor, dict) and isinstance(cursor.get("active_progress"), dict)
        else None
    )
    if active_progress and str(active_progress.get("state") or "").lower() == "running":
        updated_at = _parse_iso_naive(active_progress.get("updated_at"))
        if updated_at is None:
            updated_at = sr.last_run_at
        if (now - updated_at) <= timedelta(seconds=ACTIVE_PROGRESS_STALE_SECONDS):
            return True
    if sr.last_error:
        return False
    if sr.last_success_at is not None and sr.last_run_at <= sr.last_success_at:
        return False
    return (now - sr.last_run_at) <= timedelta(seconds=RUNNING_STALE_SECONDS)


def _queued_progress_is_fresh(active_progress: dict | None, now: datetime) -> bool:
    if not isinstance(active_progress, dict):
        return False
    if str(active_progress.get("state") or "").lower() != "queued":
        return False
    updated_at = _parse_iso_naive(active_progress.get("updated_at"))
    if updated_at is None:
        return True
    return (now - updated_at) <= timedelta(seconds=RUNNING_STALE_SECONDS)


def _safe_int(value: object) -> int | None:
    try:
        parsed = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def get_busy_sources(db, requested_sources: list[str] | tuple[str, ...] | None = None) -> list[str]:
    active_sources = set(get_active_ingest_sources(requested_sources))
    source_runs = db.query(SourceRun).all()
    if requested_sources:
        allowed = {str(source).strip() for source in requested_sources if str(source).strip()}
        source_runs = [sr for sr in source_runs if sr.source in allowed]
    now = utc_now_naive()
    busy: list[str] = list(active_sources)
    for sr in source_runs:
        cursor = load_source_cursor(sr)
        if _source_is_running(sr, cursor, now):
            busy.append(sr.source)
    return sorted(set(busy))


def top_job_cities(db, *, limit: int = 50) -> list[tuple[str, int]]:
    active_user_id = _safe_int(get_active_user_id(db))
    q = db.query(Job.company_city)
    if active_user_id is not None:
        q = q.join(UserJob, UserJob.job_id == Job.id).filter(UserJob.user_id == active_user_id)
    rows = q.filter(Job.company_city.isnot(None)).all()
    counter: dict[str, int] = {}
    for (city,) in rows:
        city = str(city or "").strip()
        if not city:
            continue
        counter[city] = counter.get(city, 0) + 1
    return sorted(counter.items(), key=lambda x: (-x[1], x[0]))[: max(0, int(limit))]


def build_source_statuses(
    db,
    *,
    include_known_sources: bool = False,
    allowed_sources: list[str] | tuple[str, ...] | None = None,
) -> list[dict]:
    def _to_int(val, default: int = 0) -> int:
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    active_sources = set(get_active_ingest_sources())
    active_user_id = _safe_int(get_active_user_id(db))
    source_runs = db.query(SourceRun).all()
    runs_by_source = {sr.source: sr for sr in source_runs}

    sources = set(runs_by_source.keys())
    sources.update(active_sources)
    if include_known_sources:
        sources.update(KNOWN_INGEST_SOURCES)
    jobs_source_query = db.query(Job.source).filter(Job.source.isnot(None))
    if active_user_id is not None:
        jobs_source_query = jobs_source_query.join(UserJob, UserJob.job_id == Job.id).filter(
            UserJob.user_id == active_user_id
        )
    sources.update(s for (s,) in jobs_source_query.distinct().all() if s)
    if allowed_sources is not None:
        allowed = {
            str(source).strip()
            for source in allowed_sources
            if str(source).strip()
        }
        sources = {source for source in sources if source in allowed}

    statuses = []
    now = utc_now_naive()
    for source in sorted(sources):
        sr = runs_by_source.get(source)
        cursor = load_source_cursor(sr)
        user_key = f"user:{int(active_user_id)}" if active_user_id is not None else ""
        run_stats_by_user = (
            cursor.get("last_run_stats_by_user")
            if isinstance(cursor.get("last_run_stats_by_user"), dict)
            else {}
        )
        user_run_stats = (
            run_stats_by_user.get(user_key)
            if user_key and isinstance(run_stats_by_user.get(user_key), dict)
            else None
        )
        run_stats = (
            user_run_stats
            if isinstance(user_run_stats, dict)
            else (
                (cursor.get("last_run_stats") if isinstance(cursor.get("last_run_stats"), dict) else {})
                if active_user_id is None
                else {}
            )
        )
        last_error_by_user = (
            cursor.get("last_error_by_user")
            if isinstance(cursor.get("last_error_by_user"), dict)
            else {}
        )
        user_last_error = (
            str(last_error_by_user.get(user_key) or "").strip()
            if user_key
            else ""
        )
        has_user_history = bool(isinstance(user_run_stats, dict) and user_run_stats)
        fetched = _to_int(run_stats.get("fetched"), 0)
        fetched_raw = _to_int(run_stats.get("fetched_raw"), fetched)
        created = _to_int(run_stats.get("created"), 0)
        quality_total = _to_int(run_stats.get("mapping_total"), 0)
        quality_pct_val = run_stats.get("mapping_quality_pct")
        quality_pct = None
        try:
            if quality_total > 0 and quality_pct_val is not None:
                quality_pct = int(quality_pct_val)
                if quality_pct < 0:
                    quality_pct = 0
                if quality_pct > 100:
                    quality_pct = 100
        except (TypeError, ValueError):
            quality_pct = None
        quality_top_missing = _quality_top_missing_from_rates(
            run_stats.get("mapping_missing_rates_pct"),
            limit=2,
        )
        active_progress = (
            cursor.get("active_progress")
            if isinstance(cursor.get("active_progress"), dict)
            else None
        )
        progress_user_id = _safe_int(
            (active_progress or {}).get("user_id")
            if isinstance(active_progress, dict)
            else cursor.get("active_user_id")
        )
        foreign_progress = bool(
            active_user_id is not None
            and progress_user_id is not None
            and progress_user_id != active_user_id
        )
        run_id = ""
        if isinstance(active_progress, dict) and not foreign_progress:
            run_id = str(active_progress.get("run_id") or "").strip()
        if not run_id and (not foreign_progress):
            run_id = str(cursor.get("active_run_id") or "").strip()
        if not run_id:
            run_id = str(cursor.get("last_run_id") or "").strip()
        progress_pct = None
        progress_detail = ""
        running_since_unix = None
        active_progress_state = str((active_progress or {}).get("state") or "").lower()
        active_progress_running = active_progress_state == "running"
        active_progress_queued = active_progress_state == "queued"
        if foreign_progress:
            active_progress_running = False
            active_progress_queued = False
        source_finished = bool(
            (
                has_user_history
                or (
                    sr
                    and sr.last_run_at
                    and (
                        sr.last_error
                        or (sr.last_success_at is not None and sr.last_run_at <= sr.last_success_at)
                    )
                )
            )
            and not active_progress_running
            and not active_progress_queued
        )

        runner_active = source in active_sources and not source_finished and (not foreign_progress)

        if foreign_progress:
            if sr is None:
                status_key = "never"
            elif has_user_history and user_last_error:
                status_key = "error"
            elif has_user_history:
                status_key = "ok"
            elif sr.last_error:
                status_key = "error"
            elif sr.last_success_at:
                status_key = "ok"
            else:
                status_key = "never"
        elif (active_user_id is not None and not has_user_history) and not runner_active:
            status_key = "never"
        elif (sr is None and not has_user_history) and not runner_active:
            status_key = "never"
        elif (
            active_progress_running
            and (_source_is_running(sr, cursor, now) or runner_active)
        ):
            status_key = "running"
            progress_pct = _to_int(active_progress.get("pct"), 0) if active_progress else 0
            if progress_pct < 0:
                progress_pct = 0
            if progress_pct > 100:
                progress_pct = 100
            progress_detail = str(active_progress.get("detail") or "").strip() if active_progress else ""
            if sr and sr.last_run_at:
                running_since_unix = int(
                    sr.last_run_at.replace(tzinfo=timezone.utc).timestamp()
                )
        elif active_progress_queued and (_queued_progress_is_fresh(active_progress, now) or runner_active):
            status_key = "queued"
            progress_pct = 0
        elif runner_active and not active_progress_running:
            status_key = "queued"
            progress_pct = 0
        elif (
            sr.last_run_at
            and (sr.last_success_at is None or sr.last_run_at > sr.last_success_at)
            and (not sr.last_error)
            and _source_is_running(sr, cursor, now, runner_active=runner_active)
        ):
            status_key = "running"
            # Runner is active but has not published detailed progress yet.
            progress_pct = 0
            running_since_unix = int(
                sr.last_run_at.replace(tzinfo=timezone.utc).timestamp()
            )
        elif (
            sr.last_run_at
            and (sr.last_success_at is None or sr.last_run_at > sr.last_success_at)
            and (not sr.last_error)
        ):
            status_key = "interrupted"
        elif has_user_history and user_last_error:
            status_key = "error"
        elif has_user_history:
            status_key = "ok"
        elif sr.last_error:
            status_key = "error"
        elif sr.last_success_at:
            status_key = "ok"
        else:
            status_key = "never"

        if has_user_history:
            err = user_last_error
        elif active_user_id is not None:
            err = ""
        else:
            err = (sr.last_error or "") if sr else ""
        if len(err) > 220:
            err = err[:220] + "..."

        status_label_map = {
            "ok": "ok",
            "error": "error",
            "never": "never",
            "running": "running",
            "queued": "queued",
            "interrupted": "interrupted",
        }
        status_label = status_label_map.get(status_key, status_key)
        user_finished_at = _parse_iso_naive(run_stats.get("finished_at"))
        if active_user_id is not None:
            last_success_text = format_dt_de_time_sec(user_finished_at) if user_finished_at else ""
            last_run_text = format_dt_de_time_sec(user_finished_at) if user_finished_at else ""
        else:
            last_success_text = format_dt_de_time_sec(sr.last_success_at) if sr else ""
            last_run_text = format_dt_de_time_sec(sr.last_run_at) if sr else ""

        statuses.append(
            {
                "source": source,
                "status_key": status_key,
                "status_label": status_label,
                "progress_pct": progress_pct,
                "progress_detail": progress_detail,
                "running_since_unix": running_since_unix,
                "run_id": run_id or None,
                "last_success": last_success_text,
                "last_run": last_run_text,
                "fetched": fetched,
                "fetched_raw": fetched_raw,
                "created": created,
                "quality_pct": quality_pct,
                "quality_total": quality_total,
                "quality_top_missing": quality_top_missing,
                "last_error": err,
            }
        )

    return statuses
