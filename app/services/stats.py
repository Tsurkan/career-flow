import json
from json import JSONDecodeError
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from app.db import SessionLocal
from app.services.application_status import (
    NO_RESPONSE_DAYS,
    is_no_response,
    is_report_candidate,
    normalize_ergebnis,
)
from app.services.application_apply_metadata import normalize_apply_channel
from app.services.stats_aggregations import (
    build_art_rows,
    build_dimension_tables,
    build_funnel,
    build_recent_rows,
    build_response_time,
    build_score_bins,
    build_score_by_status,
    build_summary,
    build_tag_tables,
    status_from_actions,
)
from app.services.stats_queries import load_stats_rows
from app.services.time_utils import utc_now_naive

PERIODS = [7, 30, 90]
TREND_WEEKS = 8
STUCK_STATUSES = ("draft_ready", "reviewed", "apply_in_progress", "waiting", "no_response")


def _pct(n: int, d: int) -> float:
    if d <= 0:
        return 0.0
    return (n * 100.0) / d


def _fmt_pct(val: float) -> str:
    if val == 0:
        return "0%"
    if abs(val - round(val)) < 0.05:
        return f"{int(round(val))}%"
    return f"{val:.1f}%"


def _load_tags(tags_json: str | None) -> list[str]:
    if not tags_json:
        return []
    try:
        data = json.loads(tags_json)
        if isinstance(data, list):
            out = []
            for x in data:
                s = str(x).strip().lower()
                if s:
                    out.append(s)
            return out
    except (TypeError, JSONDecodeError):
        pass
    return []


def _build_job_map(jobs_rows: list[Any]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for row in jobs_rows:
        out[int(row.id)] = {
            "id": row.id,
            "source": row.source or "unknown",
            "city": row.company_city or "",
            "is_remote": bool(row.is_remote),
            "language": row.language_guess or "unknown",
            "seniority": row.seniority_guess or "unknown",
            "employment": row.employment_type_guess or "unknown",
            "tags_json": row.tags_json,
            "url": row.url or "",
            "description_text": row.description_text or "",
            "vacancy_full_text": row.vacancy_full_text or "",
            "score": row.score,
            "published_at": row.published_at,
            "first_seen_at": row.first_seen_at,
        }
    return out


def _empty_recent_actions() -> dict[int, dict[str, set[int]]]:
    return {
        p: {
            "applied": set(),
            "reply": set(),
            "screening_call": set(),
            "interview": set(),
            "interview_tech": set(),
            "offer": set(),
            "rejected": set(),
        }
        for p in PERIODS
    }


def _collect_action_state(
    actions_rows: list[tuple[Any, Any, Any]],
    *,
    now: datetime,
) -> tuple[dict[int, dict[str, datetime]], set[int], set[int], set[int], dict[int, dict[str, set[int]]]]:
    action_times: dict[int, dict[str, datetime]] = defaultdict(dict)
    hidden_job_ids: set[int] = set()
    deleted_ids: set[int] = set()
    applied_action_ids: set[int] = set()
    recent_actions = _empty_recent_actions()

    for job_id_raw, action_type_raw, action_at in actions_rows:
        if action_at is None:
            continue
        job_id = int(job_id_raw or 0)
        action_type = str(action_type_raw or "").strip().lower()
        if not job_id or not action_type:
            continue

        if action_type == "hidden":
            hidden_job_ids.add(job_id)
        if action_type == "applied":
            applied_action_ids.add(job_id)
        if action_type == "deleted":
            deleted_ids.add(job_id)

        cur = action_times[job_id].get(action_type)
        if cur is None or action_at < cur:
            action_times[job_id][action_type] = action_at

        for period_days in PERIODS:
            if action_at >= now - timedelta(days=period_days):
                if action_type in recent_actions[period_days]:
                    recent_actions[period_days][action_type].add(job_id)

    return action_times, hidden_job_ids, deleted_ids, applied_action_ids, recent_actions


def _collect_apps_state(
    apps_rows: list[tuple[Any, Any, Any, Any, Any, Any, Any, Any]],
    *,
    now: datetime,
) -> tuple[dict[int, dict[str, Any]], int]:
    apps_by_job: dict[int, dict[str, Any]] = {}
    report_candidates = 0
    for (
        job_id,
        bewerbungsdatum,
        ergebnis,
        ergebnis_datum,
        art_der_bewerbung,
        last_reported_at,
        last_reported_ergebnis,
        apply_channel,
    ) in apps_rows:
        apps_by_job[int(job_id)] = {
            "job_id": job_id,
            "bewerbungsdatum": bewerbungsdatum,
            "ergebnis": ergebnis,
            "ergebnis_datum": ergebnis_datum,
            "art": art_der_bewerbung,
            "jobcenter_last_reported_at": last_reported_at,
            "jobcenter_last_reported_ergebnis": last_reported_ergebnis,
            "apply_channel": apply_channel,
        }

    for app in apps_by_job.values():
        if is_report_candidate(
            app.get("bewerbungsdatum"),
            app.get("ergebnis"),
            app.get("jobcenter_last_reported_at"),
            app.get("jobcenter_last_reported_ergebnis"),
            now,
        ):
            report_candidates += 1
    return apps_by_job, report_candidates


def _derive_status_state(
    *,
    applied_job_ids: set[int],
    apps_by_job: dict[int, dict[str, Any]],
    action_times: dict[int, dict[str, datetime]],
    now: datetime,
) -> tuple[dict[int, str], Counter]:
    status_by_job: dict[int, str] = {}
    status_counts: Counter = Counter()
    for job_id in applied_job_ids:
        app = apps_by_job.get(job_id)
        status = ""
        if app:
            norm = normalize_ergebnis(app.get("ergebnis"))
            if norm and norm != "other":
                status = norm
            elif norm == "other":
                status = status_from_actions(action_times.get(job_id, {})) or "other"
            else:
                if is_no_response(
                    app.get("bewerbungsdatum"),
                    app.get("ergebnis"),
                    now,
                ):
                    status = "no_response"
                elif app.get("bewerbungsdatum"):
                    status = "waiting"
        if not status:
            status = status_from_actions(action_times.get(job_id, {}))
        if not status:
            status = "applied_only"
        status_by_job[job_id] = status
        status_counts[status] += 1
    return status_by_job, status_counts


def _collect_pipeline_state(pipeline_rows: list[Any]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for row in pipeline_rows:
        out[int(row.job_id)] = {
            "job_id": row.job_id,
            "status": str(row.status or "").strip().lower(),
            "apply_channel": row.apply_channel,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
    return out


def _collect_draft_state(draft_rows: list[Any]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for row in draft_rows:
        out[int(row.job_id)] = {
            "job_id": row.job_id,
            "created_at": row.created_at,
            "last_generated_at": row.last_generated_at,
            "last_reviewed_at": row.last_reviewed_at,
        }
    return out


def _build_matrix_rows(keys: list[str], counts_by_key: dict[str, Counter]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in keys:
        counts = counts_by_key.get(key) or Counter()
        applied = int(counts.get("applied", 0))
        response = int(counts.get("reply", 0) + counts.get("interview", 0) + counts.get("offer", 0) + counts.get("rejected", 0))
        rows.append(
            {
                "key": key,
                "applied": applied,
                "reply": int(counts.get("reply", 0)),
                "interview": int(counts.get("interview", 0)),
                "offer": int(counts.get("offer", 0)),
                "rejected": int(counts.get("rejected", 0)),
                "no_response": int(counts.get("no_response", 0)),
                "waiting": int(counts.get("waiting", 0)),
                "other": int(counts.get("other", 0)),
                "response": response,
                "response_rate": _fmt_pct(_pct(response, applied)),
                "offer_rate": _fmt_pct(_pct(int(counts.get("offer", 0)), applied)),
            }
        )
    return [row for row in rows if row["applied"] > 0]


def _fallback_channel_from_art(art: int | None) -> str:
    if art == 4:
        return "email"
    if art == 3:
        return "source_portal"
    return "manual_other"


def _build_channel_rows(
    *,
    apps_by_job: dict[int, dict[str, Any]],
    pipeline_by_job: dict[int, dict[str, Any]],
    status_by_job: dict[int, str],
) -> list[dict[str, Any]]:
    counts_by_channel: dict[str, Counter] = defaultdict(Counter)
    for job_id, app in apps_by_job.items():
        pipeline_item = pipeline_by_job.get(job_id) or {}
        channel = normalize_apply_channel(
            app.get("apply_channel")
            or pipeline_item.get("apply_channel")
            or _fallback_channel_from_art(app.get("art"))
        )
        status = status_by_job.get(job_id, "other")
        counts_by_channel[channel]["applied"] += 1
        counts_by_channel[channel][status] += 1
    keys = ["email", "gmail_draft", "company_site", "source_portal", "manual_other"]
    return _build_matrix_rows(keys, counts_by_channel)


def _age_days(now: datetime, dt: datetime | None) -> int:
    if not isinstance(dt, datetime):
        return 0
    return max(0, int((now - dt).total_seconds() // 86400))


def _build_stuck_rows(
    *,
    now: datetime,
    pipeline_by_job: dict[int, dict[str, Any]],
    apps_by_job: dict[int, dict[str, Any]],
    status_by_job: dict[int, str],
) -> list[dict[str, Any]]:
    ages: dict[str, list[int]] = {status: [] for status in STUCK_STATUSES}
    for row in pipeline_by_job.values():
        status = str(row.get("status") or "").strip().lower()
        if status in {"draft_ready", "reviewed", "apply_in_progress"}:
            ages[status].append(_age_days(now, row.get("updated_at")))
    for job_id, status in status_by_job.items():
        if status not in {"waiting", "no_response"}:
            continue
        app = apps_by_job.get(job_id) or {}
        ages[status].append(_age_days(now, app.get("bewerbungsdatum")))

    rows: list[dict[str, Any]] = []
    for status in STUCK_STATUSES:
        values = ages[status]
        if not values:
            continue
        rows.append(
            {
                "status": status,
                "count": len(values),
                "oldest_days": max(values),
                "avg_days": round(sum(values) / len(values), 1),
            }
        )
    return rows


def _build_source_efficiency_rows(
    *,
    job_map: dict[int, dict[str, Any]],
    pipeline_by_job: dict[int, dict[str, Any]],
    draft_by_job: dict[int, dict[str, Any]],
    applied_job_ids: set[int],
    response_job_ids: set[int],
    interview_job_ids: set[int],
) -> list[dict[str, Any]]:
    rows_by_source: dict[str, Counter] = defaultdict(Counter)
    for job_id, job in job_map.items():
        source = job.get("source") or "unknown"
        rows_by_source[source]["found"] += 1
        if job_id in pipeline_by_job:
            rows_by_source[source]["pipeline"] += 1
        if job_id in draft_by_job:
            rows_by_source[source]["drafts"] += 1
        if job_id in applied_job_ids:
            rows_by_source[source]["applied"] += 1
        if job_id in response_job_ids:
            rows_by_source[source]["responses"] += 1
        if job_id in interview_job_ids:
            rows_by_source[source]["interviews"] += 1

    rows: list[dict[str, Any]] = []
    for source, counts in rows_by_source.items():
        applied = int(counts.get("applied", 0))
        responses = int(counts.get("responses", 0))
        rows.append(
            {
                "source": source,
                "found": int(counts.get("found", 0)),
                "pipeline": int(counts.get("pipeline", 0)),
                "drafts": int(counts.get("drafts", 0)),
                "applied": applied,
                "responses": responses,
                "interviews": int(counts.get("interviews", 0)),
                "response_rate": _fmt_pct(_pct(responses, applied)),
            }
        )
    rows.sort(key=lambda row: (-row["applied"], -row["pipeline"], -row["found"], row["source"]))
    return rows[:30]


def _build_quality_rows(
    *,
    job_map: dict[int, dict[str, Any]],
    pipeline_by_job: dict[int, dict[str, Any]],
    draft_by_job: dict[int, dict[str, Any]],
    contact_job_ids: set[int],
    applied_job_ids: set[int],
) -> list[dict[str, Any]]:
    tracked_job_ids = set(pipeline_by_job) | set(applied_job_ids)
    if not tracked_job_ids:
        tracked_job_ids = set(job_map)
    needs_package_statuses = {"draft_ready", "reviewed", "apply_in_progress"}
    missing_package_ready = {
        job_id
        for job_id, item in pipeline_by_job.items()
        if str(item.get("status") or "").strip().lower() in needs_package_statuses and job_id not in draft_by_job
    }
    missing_full_text = {
        job_id
        for job_id in tracked_job_ids
        if not (job_map.get(job_id, {}).get("vacancy_full_text") or job_map.get(job_id, {}).get("description_text"))
    }
    missing_url = {job_id for job_id in tracked_job_ids if not (job_map.get(job_id, {}).get("url") or "").strip()}
    missing_contact = {job_id for job_id in tracked_job_ids if job_id not in contact_job_ids}
    rows = [
        ("missing_full_text", len(missing_full_text)),
        ("missing_contact", len(missing_contact)),
        ("missing_url", len(missing_url)),
        ("missing_package_ready", len(missing_package_ready)),
    ]
    return [{"metric": metric, "count": int(count)} for metric, count in rows]


def _week_start(dt: datetime) -> datetime:
    day = datetime(dt.year, dt.month, dt.day)
    return day - timedelta(days=day.weekday())


def _build_weekly_trends(
    *,
    now: datetime,
    job_map: dict[int, dict[str, Any]],
    apps_by_job: dict[int, dict[str, Any]],
    draft_by_job: dict[int, dict[str, Any]],
    action_times: dict[int, dict[str, datetime]],
) -> list[dict[str, Any]]:
    current_week = _week_start(now)
    starts = [current_week - timedelta(days=7 * idx) for idx in reversed(range(TREND_WEEKS))]
    rows = [
        {
            "week": start.strftime("%Y-%m-%d"),
            "start": start,
            "end": start + timedelta(days=7),
            "new_jobs": 0,
            "drafts": 0,
            "applied": 0,
            "responses": 0,
            "interviews": 0,
            "rejected": 0,
        }
        for start in starts
    ]

    def add_to_week(dt: datetime | None, key: str) -> None:
        if not isinstance(dt, datetime):
            return
        for row in rows:
            if row["start"] <= dt < row["end"]:
                row[key] += 1
                return

    for job in job_map.values():
        add_to_week(job.get("first_seen_at"), "new_jobs")
    for draft in draft_by_job.values():
        add_to_week(draft.get("created_at"), "drafts")
    for app in apps_by_job.values():
        add_to_week(app.get("bewerbungsdatum"), "applied")
    for actions in action_times.values():
        response_times = [
            actions.get(action_type)
            for action_type in ("reply", "screening_call", "interview", "interview_tech", "offer", "rejected")
            if actions.get(action_type)
        ]
        add_to_week(min(response_times) if response_times else None, "responses")
        interview_times = [
            actions.get(action_type)
            for action_type in ("screening_call", "interview", "interview_tech")
            if actions.get(action_type)
        ]
        add_to_week(min(interview_times) if interview_times else None, "interviews")
        add_to_week(actions.get("rejected"), "rejected")

    return [
        {key: value for key, value in row.items() if key not in {"start", "end"}}
        for row in rows
    ]


def _status_sets(status_by_job: dict[int, str]) -> dict[str, set[int]]:
    return {
        "reply": {jid for jid, st in status_by_job.items() if st == "reply"},
        "interview": {jid for jid, st in status_by_job.items() if st == "interview"},
        "offer": {jid for jid, st in status_by_job.items() if st == "offer"},
        "rejected": {jid for jid, st in status_by_job.items() if st == "rejected"},
        "no_response": {jid for jid, st in status_by_job.items() if st == "no_response"},
        "waiting": {jid for jid, st in status_by_job.items() if st == "waiting"},
        "other": {jid for jid, st in status_by_job.items() if st == "other"},
    }


def build_stats(days: int = 90) -> dict:
    db = SessionLocal()
    try:
        now = utc_now_naive()
        rows = load_stats_rows(db)
        jobs_rows = list(rows.get("jobs_rows") or [])
        apps_rows = list(rows.get("apps_rows") or [])
        actions_rows = list(rows.get("actions_rows") or [])
        pipeline_rows = list(rows.get("pipeline_rows") or [])
        draft_rows = list(rows.get("draft_rows") or [])
        contact_rows = list(rows.get("contact_rows") or [])

        job_map = _build_job_map(jobs_rows)
        action_times, hidden_job_ids, deleted_ids, applied_action_ids, recent_actions = _collect_action_state(
            actions_rows,
            now=now,
        )
        apps_by_job, report_candidates = _collect_apps_state(
            apps_rows,
            now=now,
        )
        pipeline_by_job = _collect_pipeline_state(pipeline_rows)
        draft_by_job = _collect_draft_state(draft_rows)
        contact_job_ids = {int(row.job_id) for row in contact_rows if getattr(row, "job_id", None)}

        applied_job_ids = set(apps_by_job.keys()) | applied_action_ids
        status_by_job, status_counts = _derive_status_state(
            applied_job_ids=applied_job_ids,
            apps_by_job=apps_by_job,
            action_times=action_times,
            now=now,
        )
        statuses = _status_sets(status_by_job)

        reply_job_ids = statuses["reply"]
        interview_job_ids = statuses["interview"]
        offer_job_ids = statuses["offer"]
        rejected_job_ids = statuses["rejected"]
        no_response_job_ids = statuses["no_response"]
        waiting_job_ids = statuses["waiting"]
        other_job_ids = statuses["other"]
        response_job_ids = reply_job_ids | interview_job_ids | offer_job_ids | rejected_job_ids

        summary = build_summary(
            jobs_total=len(jobs_rows),
            applied_job_ids=applied_job_ids,
            reply_job_ids=reply_job_ids,
            interview_job_ids=interview_job_ids,
            offer_job_ids=offer_job_ids,
            rejected_job_ids=rejected_job_ids,
            waiting_job_ids=waiting_job_ids,
            no_response_job_ids=no_response_job_ids,
            other_job_ids=other_job_ids,
            status_counts=status_counts,
            hidden_job_ids=hidden_job_ids,
            deleted_ids=deleted_ids,
            report_candidates=report_candidates,
        )
        funnel = build_funnel(
            applied_count=len(applied_job_ids),
            response_count=len(response_job_ids),
            interview_count=len(interview_job_ids),
            offer_count=len(offer_job_ids),
            rejected_count=len(rejected_job_ids),
            no_response_count=len(no_response_job_ids),
        )
        recent_rows = build_recent_rows(
            now=now,
            periods=PERIODS,
            job_map=job_map,
            apps_by_job=apps_by_job,
            recent_actions=recent_actions,
        )
        response_time = build_response_time(
            applied_job_ids=applied_job_ids,
            apps_by_job=apps_by_job,
            action_times=action_times,
            normalize_ergebnis_fn=normalize_ergebnis,
        )

        dim_tables = build_dimension_tables(
            applied_job_ids=applied_job_ids,
            job_map=job_map,
            status_by_job=status_by_job,
        )
        art_rows = build_art_rows(apps_by_job, status_by_job)
        score_by_status = build_score_by_status(
            job_map=job_map,
            applied_job_ids=applied_job_ids,
            reply_job_ids=reply_job_ids,
            interview_job_ids=interview_job_ids,
            offer_job_ids=offer_job_ids,
            rejected_job_ids=rejected_job_ids,
            no_response_job_ids=no_response_job_ids,
            waiting_job_ids=waiting_job_ids,
        )
        score_bins = build_score_bins(applied_job_ids, job_map, status_by_job, bins=5)
        tags_applied, tags_offer, tags_offer_rate = build_tag_tables(
            applied_job_ids=applied_job_ids,
            job_map=job_map,
            status_by_job=status_by_job,
            load_tags_fn=_load_tags,
        )
        channel_rows = _build_channel_rows(
            apps_by_job=apps_by_job,
            pipeline_by_job=pipeline_by_job,
            status_by_job=status_by_job,
        )
        stuck_rows = _build_stuck_rows(
            now=now,
            pipeline_by_job=pipeline_by_job,
            apps_by_job=apps_by_job,
            status_by_job=status_by_job,
        )
        source_efficiency_rows = _build_source_efficiency_rows(
            job_map=job_map,
            pipeline_by_job=pipeline_by_job,
            draft_by_job=draft_by_job,
            applied_job_ids=applied_job_ids,
            response_job_ids=response_job_ids,
            interview_job_ids=interview_job_ids,
        )
        quality_rows = _build_quality_rows(
            job_map=job_map,
            pipeline_by_job=pipeline_by_job,
            draft_by_job=draft_by_job,
            contact_job_ids=contact_job_ids,
            applied_job_ids=applied_job_ids,
        )
        weekly_trends = _build_weekly_trends(
            now=now,
            job_map=job_map,
            apps_by_job=apps_by_job,
            draft_by_job=draft_by_job,
            action_times=action_times,
        )

        return {
            "days": days,
            "no_response_days": NO_RESPONSE_DAYS,
            "summary": summary,
            "funnel": funnel,
            "recent_rows": recent_rows,
            "response_time": response_time,
            "sources_table": dim_tables["sources_table"],
            "cities_table": dim_tables["cities_table"],
            "remote_table": dim_tables["remote_table"],
            "language_table": dim_tables["language_table"],
            "seniority_table": dim_tables["seniority_table"],
            "employment_table": dim_tables["employment_table"],
            "art_table": art_rows,
            "channel_table": channel_rows,
            "stuck_rows": stuck_rows,
            "source_efficiency_rows": source_efficiency_rows,
            "quality_rows": quality_rows,
            "weekly_trends": weekly_trends,
            "score_by_status": score_by_status,
            "score_bins": score_bins,
            "tags_applied": tags_applied,
            "tags_offer": tags_offer,
            "tags_offer_rate": tags_offer_rate,
        }
    finally:
        db.close()
