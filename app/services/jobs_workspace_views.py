from __future__ import annotations

import re
from math import ceil

from sqlalchemy import and_, exists, or_

from app.models import ApplicationPipeline, Job, JobAction, UserJob
from app.services.application_lifecycle_views import list_processed_items, list_waiting_items
from app.services.pagination import build_pagination_links

JOBS_SEARCH_MAX_CHARS = 120
JOBS_SEARCH_MAX_TERMS = 8


def processed_sort_value_from_args(args) -> str:
    sort_value = (args.get("sort") or "newest").strip().lower()
    if sort_value not in {"oldest", "newest", "company", "company_desc", "vacancy", "vacancy_desc", "result", "result_desc"}:
        return "newest"
    return sort_value


def processed_filter_flags_from_args(args) -> dict[str, bool]:
    flags = {
        "show_offer": args.get("show_offer") == "1",
        "show_rejected": args.get("show_rejected") == "1",
        "show_no_response": args.get("show_no_response") == "1",
        "show_other": args.get("show_other") == "1",
    }
    if not any(flags.values()):
        return {
            "show_offer": True,
            "show_rejected": True,
            "show_no_response": True,
            "show_other": True,
        }
    return flags


def processed_period_days_from_args(args) -> int | None:
    raw = (args.get("period") or "").strip().lower()
    if raw in {"7", "7d"}:
        return 7
    if raw in {"30", "30d"}:
        return 30
    if raw in {"90", "90d"}:
        return 90
    return None


def processed_allowed_statuses(flags: dict[str, bool]) -> set[str]:
    statuses = set()
    if flags.get("show_offer"):
        statuses.add("offer")
    if flags.get("show_rejected"):
        statuses.add("rejected")
    if flags.get("show_no_response"):
        statuses.add("no_response")
    if flags.get("show_other"):
        statuses.add("other")
    return statuses


def filter_processed_by_period(items: list[dict[str, object]], *, period_days: int | None) -> list[dict[str, object]]:
    if period_days is None:
        return list(items)
    return [row for row in items if int(row.get("age_days") or 0) <= period_days]


def _processed_status_rank(status_key: str) -> int:
    order = {
        "offer": 0,
        "rejected": 1,
        "no_response": 2,
        "other": 3,
    }
    return order.get(str(status_key or "").strip().lower(), 99)


def sort_processed_items(items: list[dict[str, object]], *, sort_value: str) -> list[dict[str, object]]:
    rows = list(items)
    if sort_value == "oldest":
        rows.sort(key=lambda row: int(row.get("_sort_ts") or 0))
        return rows
    if sort_value == "company_desc":
        rows.sort(
            key=lambda row: (
                str(row.get("company") or "").lower(),
                str(row.get("title") or "").lower(),
                -int(row.get("_sort_ts") or 0),
            ),
            reverse=True,
        )
        return rows
    if sort_value == "company":
        rows.sort(
            key=lambda row: (
                str(row.get("company") or "").lower(),
                str(row.get("title") or "").lower(),
                -int(row.get("_sort_ts") or 0),
            )
        )
        return rows
    if sort_value == "vacancy_desc":
        rows.sort(
            key=lambda row: (
                str(row.get("title") or "").lower(),
                str(row.get("company") or "").lower(),
                -int(row.get("_sort_ts") or 0),
            ),
            reverse=True,
        )
        return rows
    if sort_value == "vacancy":
        rows.sort(
            key=lambda row: (
                str(row.get("title") or "").lower(),
                str(row.get("company") or "").lower(),
                -int(row.get("_sort_ts") or 0),
            )
        )
        return rows
    if sort_value == "result_desc":
        rows.sort(
            key=lambda row: (
                _processed_status_rank(str(row.get("status_key") or "")),
                -int(row.get("_sort_ts") or 0),
                str(row.get("company") or "").lower(),
            ),
            reverse=True,
        )
        return rows
    if sort_value == "result":
        rows.sort(
            key=lambda row: (
                _processed_status_rank(str(row.get("status_key") or "")),
                -int(row.get("_sort_ts") or 0),
                str(row.get("company") or "").lower(),
            )
        )
        return rows
    rows.sort(key=lambda row: int(row.get("_sort_ts") or 0), reverse=True)
    return rows


def processed_status_counts(items: list[dict[str, object]]) -> dict[str, int]:
    counts = {
        "offer": 0,
        "rejected": 0,
        "no_response": 0,
        "other": 0,
    }
    for row in items:
        key = str(row.get("status_key") or "")
        if key in counts:
            counts[key] += 1
    return counts


def waiting_filter_flags_from_args(args) -> dict[str, bool]:
    flags = {
        "show_waiting": args.get("show_waiting") == "1",
        "show_reply": args.get("show_reply") == "1",
        "show_interview": args.get("show_interview") == "1",
        "show_action_required": args.get("show_action_required") == "1",
    }
    if not any(value for key, value in flags.items() if key != "show_action_required"):
        return {
            "show_waiting": True,
            "show_reply": True,
            "show_interview": True,
            "show_action_required": flags["show_action_required"],
        }
    return flags


def waiting_allowed_statuses(flags: dict[str, bool]) -> set[str]:
    statuses = set()
    if flags.get("show_waiting"):
        statuses.add("waiting")
    if flags.get("show_reply"):
        statuses.add("reply")
    if flags.get("show_interview"):
        statuses.add("interview")
    return statuses


def filter_waiting_items(items: list[dict[str, object]], *, allowed_statuses: set[str]) -> list[dict[str, object]]:
    return [row for row in items if str(row.get("status_key") or "") in allowed_statuses]


def waiting_status_counts(items: list[dict[str, object]]) -> dict[str, int]:
    counts = {
        "waiting": 0,
        "reply": 0,
        "interview": 0,
    }
    for row in items:
        key = str(row.get("status_key") or "")
        if key in counts:
            counts[key] += 1
    return counts


def waiting_row_requires_action(row: dict[str, object]) -> bool:
    status_key = str(row.get("status_key") or "")
    if status_key in {"reply", "interview"}:
        return True
    return int(row.get("age_days") or 0) > 3


def waiting_sort_value_from_args(args) -> str:
    sort_value = (args.get("sort") or "oldest").strip().lower()
    if sort_value not in {"oldest", "newest", "company", "company_desc", "vacancy", "vacancy_desc"}:
        return "oldest"
    return sort_value


def sort_waiting_items(items: list[dict[str, object]], *, sort_value: str) -> list[dict[str, object]]:
    rows = list(items)
    if sort_value == "newest":
        rows.sort(key=lambda row: int(row.get("_sort_ts") or 0), reverse=True)
        return rows
    if sort_value == "company_desc":
        rows.sort(
            key=lambda row: (
                str(row.get("company") or "").lower(),
                str(row.get("title") or "").lower(),
                -int(row.get("age_days") or 0),
            ),
            reverse=True,
        )
        return rows
    if sort_value == "company":
        rows.sort(
            key=lambda row: (
                str(row.get("company") or "").lower(),
                -int(row.get("age_days") or 0),
                str(row.get("title") or "").lower(),
            )
        )
        return rows
    if sort_value == "vacancy_desc":
        rows.sort(
            key=lambda row: (
                str(row.get("title") or "").lower(),
                str(row.get("company") or "").lower(),
                -int(row.get("age_days") or 0),
            ),
            reverse=True,
        )
        return rows
    if sort_value == "vacancy":
        rows.sort(
            key=lambda row: (
                str(row.get("title") or "").lower(),
                str(row.get("company") or "").lower(),
                -int(row.get("age_days") or 0),
            )
        )
        return rows
    rows.sort(
        key=lambda row: (
            -int(row.get("age_days") or 0),
            -int(row.get("_sort_ts") or 0),
            str(row.get("company") or "").lower(),
        )
    )
    return rows


def jobs_filter_state_from_request_args(args) -> dict[str, object]:
    if len(args) == 0:
        state = {
            "search_text": "",
            "show_excluded": False,
            "show_hidden": False,
            "show_inactive": False,
            "show_online": True,
            "sort_by": "score",
            "source_filters_all": True,
            "source_filters": [],
            "page": 1,
        }
    else:
        source_mode = (args.get("source_mode") or "").strip().lower()
        source_filters = [
            (s or "").strip()
            for s in args.getlist("source")
            if (s or "").strip()
        ]
        try:
            page = int(args.get("page", "1"))
        except ValueError:
            page = 1
        if "show_excluded" in args:
            show_excluded = args.get("show_excluded") == "1"
        elif "hide_excluded" in args:
            show_excluded = args.get("hide_excluded") != "1"
        else:
            show_excluded = False
        state = {
            "search_text": normalize_jobs_search_text(args.get("q") or ""),
            "show_excluded": show_excluded,
            "show_hidden": args.get("show_hidden") == "1",
            "show_inactive": args.get("show_inactive") == "1",
            "show_online": args.get("show_online") == "1",
            "sort_by": args.get("sort", "score"),
            "source_filters_all": source_mode != "custom",
            "source_filters": source_filters,
            "page": page,
        }
    state["page"] = max(1, int(state.get("page") or 1))
    state["search_text"] = normalize_jobs_search_text(state.get("search_text") or "")
    return state


def normalize_jobs_search_text(value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "").strip())
    if len(text) > JOBS_SEARCH_MAX_CHARS:
        text = text[:JOBS_SEARCH_MAX_CHARS].strip()
    return text


def jobs_search_terms(value: object) -> list[str]:
    return [
        term.strip()
        for term in re.split(r"\s+", normalize_jobs_search_text(value))
        if term.strip()
    ][:JOBS_SEARCH_MAX_TERMS]


def _escape_like(value: str) -> str:
    return (
        str(value or "")
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def load_available_job_sources(db, *, user_id: int | None) -> list[str]:
    sources = {
        str(s).strip()
        for (s,) in db.query(Job.source)
        .filter(
            exists().where(
                UserJob.user_id == int(user_id or 0),
                UserJob.job_id == Job.id,
            )
        )
        .filter(Job.source.isnot(None))
        .distinct()
        .all()
        if str(s or "").strip()
    }
    return sorted(sources)


def build_jobs_base_query(
    db,
    *,
    user_id: int | None,
    search_text: str = "",
    show_excluded: bool,
    source_filters: list[str],
    source_filters_all: bool,
    show_hidden: bool,
    show_inactive: bool,
    show_online: bool,
    inactive_cutoff,
):
    uid = int(user_id or 0)
    if uid <= 0:
        return db.query(Job).filter(False)

    q = db.query(Job).join(
        UserJob,
        and_(
            UserJob.job_id == Job.id,
            UserJob.user_id == uid,
        ),
    )
    search_terms = jobs_search_terms(search_text)

    q = q.filter(
        (Job.availability_status.is_(None)) | (Job.availability_status != "unavailable")
    )

    for term in search_terms:
        like = f"%{_escape_like(term)}%"
        q = q.filter(
            or_(
                Job.title.ilike(like, escape="\\"),
                Job.company_name.ilike(like, escape="\\"),
            )
        )

    if not show_excluded:
        q = q.filter(UserJob.is_excluded == 0)

    if source_filters:
        q = q.filter(Job.source.in_(source_filters))
    elif not source_filters_all:
        if show_online:
            q = q.filter(Job.is_remote == 1)
        else:
            q = q.filter(Job.id == -1)

    if not show_inactive:
        q = q.filter(
            (Job.last_seen_at.is_(None)) | (Job.last_seen_at >= inactive_cutoff)
        )

    if not show_online:
        q = q.filter((Job.is_remote.is_(None)) | (Job.is_remote == 0))

    q = q.filter(
        ~exists().where(
            JobAction.job_id == Job.id,
            JobAction.action_type == "applied",
            JobAction.user_id == user_id,
        )
    )
    q = q.filter(
        ~exists().where(
            JobAction.job_id == Job.id,
            JobAction.action_type == "deleted",
            JobAction.user_id == user_id,
        )
    )
    q = q.filter(
        ~exists().where(
            ApplicationPipeline.job_id == Job.id,
            ApplicationPipeline.user_id == user_id,
        )
    )

    if not show_hidden:
        q = q.filter(
            ~exists().where(
                JobAction.job_id == Job.id,
                JobAction.action_type == "hidden",
                JobAction.user_id == user_id,
            )
        )

    return q


def parse_page_from_args(args) -> int:
    try:
        page = int(args.get("page", "1"))
    except ValueError:
        page = 1
    return max(1, page)


def _paginate_items(items: list[dict[str, object]], *, page: int, page_size: int) -> dict[str, object]:
    safe_page_size = max(1, int(page_size or 1))
    items_total = len(items)
    total_pages = max(1, int(ceil(items_total / float(safe_page_size))))
    safe_page = min(max(1, int(page or 1)), total_pages)
    start = (safe_page - 1) * safe_page_size
    end = start + safe_page_size
    return {
        "items": items[start:end],
        "items_total": items_total,
        "page": safe_page,
        "total_pages": total_pages,
        "page_links": build_pagination_links(page=safe_page, total_pages=total_pages),
        "page_size": safe_page_size,
    }


def build_waiting_page_payload(db, *, args, page_size: int) -> dict[str, object]:
    sort_by = waiting_sort_value_from_args(args)
    filter_flags = waiting_filter_flags_from_args(args)
    allowed_statuses = waiting_allowed_statuses(filter_flags)
    page = parse_page_from_args(args)

    items_source = list_waiting_items(db)
    status_counts = waiting_status_counts(items_source)
    if filter_flags["show_action_required"]:
        items_all = sort_waiting_items(
            [row for row in items_source if waiting_row_requires_action(row)],
            sort_value=sort_by,
        )
    else:
        items_all = sort_waiting_items(
            filter_waiting_items(items_source, allowed_statuses=allowed_statuses),
            sort_value=sort_by,
        )

    return {
        **_paginate_items(items_all, page=page, page_size=page_size),
        "sort_by": sort_by,
        "status_counts": status_counts,
        **filter_flags,
    }


def build_processed_page_payload(db, *, args, page_size: int) -> dict[str, object]:
    sort_by = processed_sort_value_from_args(args)
    period_days = processed_period_days_from_args(args)
    filter_flags = processed_filter_flags_from_args(args)
    allowed_statuses = processed_allowed_statuses(filter_flags)
    page = parse_page_from_args(args)

    items_all = list_processed_items(db, allowed_statuses=allowed_statuses)
    items_all = filter_processed_by_period(items_all, period_days=period_days)
    items_all = sort_processed_items(items_all, sort_value=sort_by)
    status_counts = processed_status_counts(items_all)

    return {
        **_paginate_items(items_all, page=page, page_size=page_size),
        "sort_by": sort_by,
        "status_counts": status_counts,
        "period_days": period_days,
        **filter_flags,
    }
