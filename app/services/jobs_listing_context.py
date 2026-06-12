from __future__ import annotations

from sqlalchemy import exists

from app.models import Job
from app.models import UserJob
from app.services.jobs_discovery_feed import sanitize_source_filters
from app.services.user_context import get_active_user_id
from app.services.jobs_workspace_views import (
    build_jobs_base_query,
    jobs_filter_state_from_request_args,
    load_available_job_sources,
)


def build_jobs_listing_context(
    db,
    args,
    *,
    inactive_cutoff,
    show_inactive: bool = False,
) -> dict[str, object]:
    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0

    state = jobs_filter_state_from_request_args(args)
    search_text = str(state.get("search_text") or "")
    show_excluded = bool(state.get("show_excluded"))
    show_hidden = bool(state.get("show_hidden"))
    show_online = bool(state.get("show_online"))
    sort_by = str(state.get("sort_by") or "score")
    source_filters_all = bool(state.get("source_filters_all"))
    source_filters = [
        str(source).strip()
        for source in (state.get("source_filters") or [])
        if str(source).strip()
    ]
    page = max(1, int(state.get("page") or 1))

    available_sources = load_available_job_sources(db, user_id=user_id)
    source_filters = sanitize_source_filters(available_sources, source_filters)

    query = build_jobs_base_query(
        db,
        user_id=user_id,
        search_text=search_text,
        show_excluded=show_excluded,
        source_filters=source_filters,
        source_filters_all=source_filters_all,
        show_hidden=show_hidden,
        show_inactive=bool(show_inactive),
        show_online=show_online,
        inactive_cutoff=inactive_cutoff,
    )
    has_online = (
        db.query(Job.id)
        .filter(
            Job.is_remote == 1,
            exists().where(
                UserJob.user_id == user_id,
                UserJob.job_id == Job.id,
            ),
        )
        .first()
        is not None
    )

    return {
        "active_user_id": user_id,
        "query": query,
        "search_text": search_text,
        "show_excluded": show_excluded,
        "show_hidden": show_hidden,
        "show_online": show_online,
        "sort_by": sort_by,
        "source_filters_all": source_filters_all,
        "source_filters": source_filters,
        "page": page,
        "available_sources": available_sources,
        "has_online": has_online,
    }
