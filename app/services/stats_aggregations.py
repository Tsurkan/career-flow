from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from statistics import median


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


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(median(values))


def _avg(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(sum(values) / len(values))


def _summarize_deltas(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "median": 0.0, "avg": 0.0, "p75": 0.0}
    vals = sorted(values)
    p75_index = int(round(0.75 * (len(vals) - 1)))
    return {
        "count": len(vals),
        "median": _median(vals),
        "avg": _avg(vals),
        "p75": float(vals[p75_index]),
    }


def _status_from_actions(action_times: dict[str, datetime]) -> str:
    if not action_times:
        return ""
    latest_type = ""
    latest_time = None
    for action_type in (
        "reply",
        "screening_call",
        "interview",
        "interview_tech",
        "offer",
        "rejected",
    ):
        dt = action_times.get(action_type)
        if not dt:
            continue
        if latest_time is None or dt > latest_time:
            latest_time = dt
            latest_type = action_type
    if latest_type in ("interview_tech", "screening_call"):
        return "interview"
    return latest_type or ""


def _build_dim_table(
    applied_job_ids: set[int],
    job_map: dict[int, dict],
    status_by_job: dict[int, str],
    key_fn,
    max_rows: int = 30,
) -> list[dict]:
    data: dict[str, dict] = {}
    for job_id in applied_job_ids:
        job = job_map.get(job_id)
        if not job:
            continue
        key = key_fn(job) or "unknown"
        row = data.get(key)
        if not row:
            row = {
                "key": key,
                "applied": 0,
                "reply": 0,
                "interview": 0,
                "offer": 0,
                "rejected": 0,
                "no_response": 0,
                "waiting": 0,
                "other": 0,
            }
            data[key] = row
        row["applied"] += 1
        status = status_by_job.get(job_id, "")
        if status in row:
            row[status] += 1

    rows = []
    for key, row in data.items():
        response = row["reply"] + row["interview"] + row["offer"] + row["rejected"]
        row["response"] = response
        row["response_rate"] = _fmt_pct(_pct(response, row["applied"]))
        row["offer_rate"] = _fmt_pct(_pct(row["offer"], row["applied"]))
        row["rejected_rate"] = _fmt_pct(_pct(row["rejected"], row["applied"]))
        row["no_response_rate"] = _fmt_pct(_pct(row["no_response"], row["applied"]))
        rows.append(row)

    rows.sort(key=lambda r: (-r["applied"], r["key"]))
    return rows[:max_rows]


def _build_score_bins(
    applied_job_ids: set[int],
    job_map: dict[int, dict],
    status_by_job: dict[int, str],
    bins: int = 5,
) -> list[dict]:
    scores = [
        job_map[jid]["score"]
        for jid in applied_job_ids
        if jid in job_map and job_map[jid]["score"] is not None
    ]
    if not scores:
        return []

    min_s = min(scores)
    max_s = max(scores)
    if min_s == max_s:
        rows = [
            {
                "range": f"{min_s:.1f}",
                "applied": len(scores),
                "reply": 0,
                "interview": 0,
                "offer": 0,
                "rejected": 0,
                "no_response": 0,
                "waiting": 0,
            }
        ]
        for jid in applied_job_ids:
            job = job_map.get(jid)
            if not job:
                continue
            status = status_by_job.get(jid, "")
            if status in rows[0]:
                rows[0][status] += 1
        row = rows[0]
        response = row["reply"] + row["interview"] + row["offer"] + row["rejected"]
        row["response_rate"] = _fmt_pct(_pct(response, row["applied"]))
        row["offer_rate"] = _fmt_pct(_pct(row["offer"], row["applied"]))
        row["rejected_rate"] = _fmt_pct(_pct(row["rejected"], row["applied"]))
        row["no_response_rate"] = _fmt_pct(_pct(row["no_response"], row["applied"]))
        return rows

    step = (max_s - min_s) / bins
    rows = []
    for i in range(bins):
        start = min_s + i * step
        end = min_s + (i + 1) * step
        label = f"{start:.1f}-{end:.1f}"
        rows.append(
            {
                "range": label,
                "applied": 0,
                "reply": 0,
                "interview": 0,
                "offer": 0,
                "rejected": 0,
                "no_response": 0,
                "waiting": 0,
            }
        )

    for jid in applied_job_ids:
        job = job_map.get(jid)
        if not job:
            continue
        score = job["score"]
        if score is None:
            continue
        idx = int((score - min_s) / step) if step > 0 else 0
        if idx >= bins:
            idx = bins - 1
        row = rows[idx]
        row["applied"] += 1
        status = status_by_job.get(jid, "")
        if status in row:
            row[status] += 1

    for row in rows:
        response = row["reply"] + row["interview"] + row["offer"] + row["rejected"]
        row["response_rate"] = _fmt_pct(_pct(response, row["applied"]))
        row["offer_rate"] = _fmt_pct(_pct(row["offer"], row["applied"]))
        row["rejected_rate"] = _fmt_pct(_pct(row["rejected"], row["applied"]))
        row["no_response_rate"] = _fmt_pct(_pct(row["no_response"], row["applied"]))

    return rows


def _build_dimension_tables(
    *,
    applied_job_ids: set[int],
    job_map: dict[int, dict],
    status_by_job: dict[int, str],
) -> dict[str, list[dict]]:
    return {
        "sources_table": _build_dim_table(
            applied_job_ids,
            job_map,
            status_by_job,
            lambda job: job.get("source") or "unknown",
            max_rows=30,
        ),
        "cities_table": _build_dim_table(
            applied_job_ids,
            job_map,
            status_by_job,
            lambda job: job.get("city") or "unknown",
            max_rows=30,
        ),
        "remote_table": _build_dim_table(
            applied_job_ids,
            job_map,
            status_by_job,
            lambda job: "remote" if job.get("is_remote") else "office",
            max_rows=10,
        ),
        "language_table": _build_dim_table(
            applied_job_ids,
            job_map,
            status_by_job,
            lambda job: job.get("language") or "unknown",
            max_rows=10,
        ),
        "seniority_table": _build_dim_table(
            applied_job_ids,
            job_map,
            status_by_job,
            lambda job: job.get("seniority") or "unknown",
            max_rows=10,
        ),
        "employment_table": _build_dim_table(
            applied_job_ids,
            job_map,
            status_by_job,
            lambda job: job.get("employment") or "unknown",
            max_rows=10,
        ),
    }


def _build_summary(
    *,
    jobs_total: int,
    applied_job_ids: set[int],
    reply_job_ids: set[int],
    interview_job_ids: set[int],
    offer_job_ids: set[int],
    rejected_job_ids: set[int],
    waiting_job_ids: set[int],
    no_response_job_ids: set[int],
    other_job_ids: set[int],
    status_counts: dict[str, int],
    hidden_job_ids: set[int],
    deleted_ids: set[int],
    report_candidates: int,
) -> list[dict]:
    return [
        {"label": "stats.summary.total_jobs", "value": int(jobs_total)},
        {"label": "stats.summary.applied", "value": len(applied_job_ids)},
        {"label": "stats.summary.reply", "value": len(reply_job_ids)},
        {"label": "stats.summary.interview", "value": len(interview_job_ids)},
        {"label": "stats.summary.offer", "value": len(offer_job_ids)},
        {"label": "stats.summary.rejected", "value": len(rejected_job_ids)},
        {"label": "stats.summary.waiting", "value": len(waiting_job_ids)},
        {"label": "stats.summary.no_response", "value": len(no_response_job_ids)},
        {"label": "stats.summary.other", "value": len(other_job_ids)},
        {"label": "stats.summary.applied_only", "value": int(status_counts.get("applied_only", 0))},
        {"label": "stats.summary.hidden", "value": len(hidden_job_ids)},
        {"label": "stats.summary.deleted_recent", "value": len(deleted_ids)},
        {"label": "stats.summary.report_candidates", "value": int(report_candidates)},
    ]


def _build_funnel(
    *,
    applied_count: int,
    response_count: int,
    interview_count: int,
    offer_count: int,
    rejected_count: int,
    no_response_count: int,
) -> list[dict]:
    return [
        {
            "step": "applied",
            "count": int(applied_count),
            "rate": "100%" if applied_count else "0%",
        },
        {
            "step": "response",
            "count": int(response_count),
            "rate": _fmt_pct(_pct(response_count, applied_count)),
        },
        {
            "step": "interview",
            "count": int(interview_count),
            "rate": _fmt_pct(_pct(interview_count, applied_count)),
        },
        {
            "step": "offer",
            "count": int(offer_count),
            "rate": _fmt_pct(_pct(offer_count, applied_count)),
        },
        {
            "step": "rejected",
            "count": int(rejected_count),
            "rate": _fmt_pct(_pct(rejected_count, applied_count)),
        },
        {
            "step": "no_response",
            "count": int(no_response_count),
            "rate": _fmt_pct(_pct(no_response_count, applied_count)),
        },
    ]


def _build_recent_rows(
    *,
    now: datetime,
    periods: list[int],
    job_map: dict[int, dict],
    apps_by_job: dict[int, dict],
    recent_actions: dict[int, dict[str, set[int]]],
) -> list[dict]:
    rows: list[dict] = []
    for period in periods:
        cutoff = now - timedelta(days=period)
        new_jobs = sum(
            1
            for job in job_map.values()
            if job.get("first_seen_at") and job["first_seen_at"] >= cutoff
        )
        applied_recent = sum(
            1
            for app in apps_by_job.values()
            if app.get("bewerbungsdatum") and app["bewerbungsdatum"] >= cutoff
        )
        response_recent = (
            recent_actions[period]["reply"]
            | recent_actions[period]["screening_call"]
            | recent_actions[period]["interview"]
            | recent_actions[period]["interview_tech"]
            | recent_actions[period]["offer"]
            | recent_actions[period]["rejected"]
        )
        interview_recent = (
            recent_actions[period]["screening_call"]
            | recent_actions[period]["interview"]
            | recent_actions[period]["interview_tech"]
        )
        rows.append(
            {
                "period": int(period),
                "new_jobs": int(new_jobs),
                "applied": int(applied_recent),
                "responses": len(response_recent),
                "interviews": len(interview_recent),
                "offers": len(recent_actions[period]["offer"]),
                "rejected": len(recent_actions[period]["rejected"]),
            }
        )
    return rows


def _get_event_time(
    *,
    job_id: int,
    action_types: set[str],
    app: dict | None,
    action_times: dict[int, dict[str, datetime]],
    match_ergebnis: str | None,
    normalize_ergebnis_fn,
) -> datetime | None:
    times = []
    acts = action_times.get(job_id, {})
    for action_type in action_types:
        dt = acts.get(action_type)
        if dt:
            times.append(dt)
    if not times and app and app.get("ergebnis_datum"):
        if match_ergebnis is None:
            times.append(app["ergebnis_datum"])
        elif normalize_ergebnis_fn(app.get("ergebnis")) == match_ergebnis:
            times.append(app["ergebnis_datum"])
    return min(times) if times else None


def _build_response_time(
    *,
    applied_job_ids: set[int],
    apps_by_job: dict[int, dict],
    action_times: dict[int, dict[str, datetime]],
    normalize_ergebnis_fn,
) -> list[dict]:
    response_deltas: list[float] = []
    interview_deltas: list[float] = []
    offer_deltas: list[float] = []
    rejected_deltas: list[float] = []

    for job_id in applied_job_ids:
        app = apps_by_job.get(job_id)
        applied_dt = app.get("bewerbungsdatum") if app else None
        if not applied_dt:
            applied_dt = action_times.get(job_id, {}).get("applied")
        if not applied_dt:
            continue

        response_dt = _get_event_time(
            job_id=job_id,
            action_types={"reply", "screening_call", "interview", "interview_tech", "offer", "rejected"},
            app=app,
            action_times=action_times,
            match_ergebnis=None,
            normalize_ergebnis_fn=normalize_ergebnis_fn,
        )
        if response_dt:
            response_deltas.append(max(0.0, (response_dt - applied_dt).total_seconds() / 86400))

        interview_dt = _get_event_time(
            job_id=job_id,
            action_types={"screening_call", "interview", "interview_tech"},
            app=app,
            action_times=action_times,
            match_ergebnis="interview",
            normalize_ergebnis_fn=normalize_ergebnis_fn,
        )
        if interview_dt:
            interview_deltas.append(max(0.0, (interview_dt - applied_dt).total_seconds() / 86400))

        offer_dt = _get_event_time(
            job_id=job_id,
            action_types={"offer"},
            app=app,
            action_times=action_times,
            match_ergebnis="offer",
            normalize_ergebnis_fn=normalize_ergebnis_fn,
        )
        if offer_dt:
            offer_deltas.append(max(0.0, (offer_dt - applied_dt).total_seconds() / 86400))

        rejected_dt = _get_event_time(
            job_id=job_id,
            action_types={"rejected"},
            app=app,
            action_times=action_times,
            match_ergebnis="rejected",
            normalize_ergebnis_fn=normalize_ergebnis_fn,
        )
        if rejected_dt:
            rejected_deltas.append(max(0.0, (rejected_dt - applied_dt).total_seconds() / 86400))

    return [
        {"event": "response", **_summarize_deltas(response_deltas)},
        {"event": "interview", **_summarize_deltas(interview_deltas)},
        {"event": "offer", **_summarize_deltas(offer_deltas)},
        {"event": "rejected", **_summarize_deltas(rejected_deltas)},
    ]


def _build_art_rows(apps_by_job: dict[int, dict], status_by_job: dict[int, str]) -> list[dict]:
    art_table: dict[int, dict] = {}
    for job_id, app in apps_by_job.items():
        art = app.get("art") or 0
        row = art_table.get(art)
        if not row:
            row = {
                "art": art,
                "applied": 0,
                "reply": 0,
                "interview": 0,
                "offer": 0,
                "rejected": 0,
                "no_response": 0,
                "waiting": 0,
                "other": 0,
            }
            art_table[art] = row
        row["applied"] += 1
        status = status_by_job.get(job_id, "")
        if status in row:
            row[status] += 1

    rows: list[dict] = []
    for art, row in art_table.items():
        response = row["reply"] + row["interview"] + row["offer"] + row["rejected"]
        row["response"] = response
        row["response_rate"] = _fmt_pct(_pct(response, row["applied"]))
        row["offer_rate"] = _fmt_pct(_pct(row["offer"], row["applied"]))
        row["rejected_rate"] = _fmt_pct(_pct(row["rejected"], row["applied"]))
        row["no_response_rate"] = _fmt_pct(_pct(row["no_response"], row["applied"]))
        rows.append(row)
    rows.sort(key=lambda row: row["art"])
    return rows


def _build_score_by_status(
    *,
    job_map: dict[int, dict],
    applied_job_ids: set[int],
    reply_job_ids: set[int],
    interview_job_ids: set[int],
    offer_job_ids: set[int],
    rejected_job_ids: set[int],
    no_response_job_ids: set[int],
    waiting_job_ids: set[int],
) -> list[dict]:
    def _score_stats(job_ids: set[int]) -> dict:
        scores = [
            job_map[job_id]["score"]
            for job_id in job_ids
            if job_id in job_map and job_map[job_id]["score"] is not None
        ]
        return {
            "count": len(scores),
            "avg": _avg(scores),
            "median": _median(scores),
        }

    return [
        {"status": "applied", **_score_stats(applied_job_ids)},
        {"status": "reply", **_score_stats(reply_job_ids)},
        {"status": "interview", **_score_stats(interview_job_ids)},
        {"status": "offer", **_score_stats(offer_job_ids)},
        {"status": "rejected", **_score_stats(rejected_job_ids)},
        {"status": "no_response", **_score_stats(no_response_job_ids)},
        {"status": "waiting", **_score_stats(waiting_job_ids)},
    ]


def _build_tag_tables(
    *,
    applied_job_ids: set[int],
    job_map: dict[int, dict],
    status_by_job: dict[int, str],
    load_tags_fn,
) -> tuple[list[tuple[str, int]], list[tuple[str, int]], list[dict]]:
    tag_counts = {
        "applied": Counter(),
        "reply": Counter(),
        "interview": Counter(),
        "offer": Counter(),
        "rejected": Counter(),
        "no_response": Counter(),
        "response": Counter(),
    }

    for job_id in applied_job_ids:
        job = job_map.get(job_id)
        if not job:
            continue
        tags = load_tags_fn(job.get("tags_json"))
        if not tags:
            continue
        status = status_by_job.get(job_id, "")
        for tag in tags:
            tag_counts["applied"][tag] += 1
            if status in tag_counts:
                tag_counts[status][tag] += 1
            if status in {"reply", "interview", "offer", "rejected"}:
                tag_counts["response"][tag] += 1

    tags_applied = tag_counts["applied"].most_common(30)
    tags_offer = tag_counts["offer"].most_common(30)

    tags_offer_rate: list[dict] = []
    for tag, applied_cnt in tag_counts["applied"].items():
        if applied_cnt < 3:
            continue
        offer_cnt = tag_counts["offer"].get(tag, 0)
        response_cnt = tag_counts["response"].get(tag, 0)
        tags_offer_rate.append(
            {
                "tag": tag,
                "applied": applied_cnt,
                "response": response_cnt,
                "offer": offer_cnt,
                "offer_rate": _fmt_pct(_pct(offer_cnt, applied_cnt)),
                "response_rate": _fmt_pct(_pct(response_cnt, applied_cnt)),
            }
        )
    tags_offer_rate.sort(key=lambda row: (-float(row["offer_rate"].rstrip("%")), -row["applied"], row["tag"]))
    return tags_applied, tags_offer, tags_offer_rate[:30]


def build_summary(**kwargs) -> list[dict]:
    return _build_summary(**kwargs)


def build_funnel(**kwargs) -> list[dict]:
    return _build_funnel(**kwargs)


def build_recent_rows(**kwargs) -> list[dict]:
    return _build_recent_rows(**kwargs)


def build_response_time(**kwargs) -> list[dict]:
    return _build_response_time(**kwargs)


def build_dimension_tables(**kwargs) -> dict[str, list[dict]]:
    return _build_dimension_tables(**kwargs)


def build_art_rows(apps_by_job: dict[int, dict], status_by_job: dict[int, str]) -> list[dict]:
    return _build_art_rows(apps_by_job, status_by_job)


def build_score_by_status(**kwargs) -> list[dict]:
    return _build_score_by_status(**kwargs)


def build_score_bins(
    applied_job_ids: set[int],
    job_map: dict[int, dict],
    status_by_job: dict[int, str],
    bins: int = 5,
) -> list[dict]:
    return _build_score_bins(applied_job_ids, job_map, status_by_job, bins=bins)


def build_tag_tables(**kwargs) -> tuple[list[tuple[str, int]], list[tuple[str, int]], list[dict]]:
    return _build_tag_tables(**kwargs)


def status_from_actions(action_times: dict[str, datetime]) -> str:
    return _status_from_actions(action_times)
