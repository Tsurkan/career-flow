from __future__ import annotations

from app.services.job_detail_view import build_job_detail_payload
from app.services.job_scoring_sync import build_job_score_blob, evaluate_job_score_fields
from app.services.scoring import score_job_breakdown


def build_job_detail_page_context(
    db,
    job,
    *,
    tags: list[str],
    applied: bool,
    gate_meta: dict[str, object],
    format_date,
    format_dt,
) -> tuple[dict[str, object], list[str]]:
    job_payload, related_cities = build_job_detail_payload(
        db,
        job,
        tags=tags,
        applied=applied,
    )

    score_blob = build_job_score_blob(job)
    live_score, _ = evaluate_job_score_fields(job)
    score_breakdown = score_job_breakdown(score_blob)
    job_payload.update(
        {
            "published_at": format_date(job.published_at),
            "first_seen_at": format_date(job.first_seen_at),
            "last_seen_at": format_date(job.last_seen_at),
            "score": live_score,
            "source": job.source,
            "score_breakdown": ", ".join(score_breakdown),
            "enriched_at": format_date(job.enriched_at),
            "availability_checked_at": format_dt(job.availability_checked_at),
            **gate_meta,
        }
    )
    return job_payload, related_cities


def build_jobs_smart_alerts_payload(
    db,
    *,
    q,
    format_dt,
    alert_builder,
) -> dict[str, object]:
    return {
        "smart_alerts": alert_builder(
            db,
            q,
            format_dt=format_dt,
        )
    }
