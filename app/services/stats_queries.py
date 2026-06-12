from __future__ import annotations

from typing import Any

from app.models import Application, ApplicationDraft, ApplicationPipeline, Job, JobAction, JobContact, UserJob
from app.services.user_context import get_active_user_id

STATS_ACTION_TYPES = (
    "applied",
    "hidden",
    "deleted",
    "reply",
    "screening_call",
    "interview",
    "interview_tech",
    "offer",
    "rejected",
)


def load_stats_rows(db) -> dict[str, list[Any]]:
    user_id = get_active_user_id(db)
    jobs_rows = db.query(
        Job.id,
        Job.source,
        Job.company_city,
        Job.is_remote,
        Job.language_guess,
        Job.seniority_guess,
        Job.employment_type_guess,
        Job.tags_json,
        Job.url,
        Job.description_text,
        Job.vacancy_full_text,
        UserJob.score,
        Job.published_at,
        Job.first_seen_at,
    ).join(
        UserJob,
        UserJob.job_id == Job.id,
    ).filter(
        UserJob.user_id == user_id,
    ).all()

    apps_rows = db.query(
        Application.job_id,
        Application.bewerbungsdatum,
        Application.ergebnis,
        Application.ergebnis_datum,
        Application.art_der_bewerbung,
        Application.jobcenter_last_reported_at,
        Application.jobcenter_last_reported_ergebnis,
        Application.apply_channel,
    ).filter(
        Application.user_id == user_id
    ).all()

    actions_rows = db.query(
        JobAction.job_id,
        JobAction.action_type,
        JobAction.action_at,
    ).filter(
        JobAction.user_id == user_id,
        JobAction.action_type.in_(STATS_ACTION_TYPES),
    ).all()

    pipeline_rows = db.query(
        ApplicationPipeline.job_id,
        ApplicationPipeline.status,
        ApplicationPipeline.apply_channel,
        ApplicationPipeline.created_at,
        ApplicationPipeline.updated_at,
    ).filter(
        ApplicationPipeline.user_id == user_id,
    ).all()

    draft_rows = db.query(
        ApplicationDraft.job_id,
        ApplicationDraft.created_at,
        ApplicationDraft.last_generated_at,
        ApplicationDraft.last_reviewed_at,
    ).filter(
        ApplicationDraft.user_id == user_id,
    ).all()

    contact_rows = db.query(
        JobContact.job_id,
    ).filter(
        JobContact.user_id == user_id,
    ).all()

    return {
        "jobs_rows": list(jobs_rows),
        "apps_rows": list(apps_rows),
        "actions_rows": list(actions_rows),
        "pipeline_rows": list(pipeline_rows),
        "draft_rows": list(draft_rows),
        "contact_rows": list(contact_rows),
    }
