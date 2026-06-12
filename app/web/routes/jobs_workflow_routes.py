from flask import request

from app.web.routes.jobs_actions_handlers import (
    apply_job as _handle_apply_job,
    apply_job_manual as _handle_apply_job_manual,
    delete_job as _handle_delete_job,
    enrich_job_detail as _handle_enrich_job_detail,
    hide_job as _handle_hide_job,
    mark_job_unavailable as _handle_mark_job_unavailable,
    mark_pipeline_apply_in_progress as _handle_mark_pipeline_apply_in_progress,
    reactivate_job as _handle_reactivate_job,
    save_manual_description as _handle_save_manual_description,
    save_apply_metadata as _handle_save_apply_metadata,
    save_company_profile as _handle_save_company_profile,
    save_job_edit as _handle_save_job_edit,
    save_job_contact as _handle_save_job_contact,
    unapply_job as _handle_unapply_job,
    unhide_job as _handle_unhide_job,
)


def register(app, *, jobs_action_deps):
    @app.post("/jobs/<int:job_id>/apply")
    def apply_job(job_id: int):
        return _handle_apply_job(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/manual-description-save")
    def save_manual_description(job_id: int):
        return _handle_save_manual_description(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/contact")
    def save_job_contact(job_id: int):
        return _handle_save_job_contact(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/company-profile")
    def save_company_profile(job_id: int):
        return _handle_save_company_profile(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/edit")
    def save_job_edit(job_id: int):
        return _handle_save_job_edit(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/apply-metadata")
    def save_apply_metadata(job_id: int):
        return _handle_save_apply_metadata(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/enrich")
    def enrich_job_detail(job_id: int):
        return _handle_enrich_job_detail(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/apply-manual")
    def apply_job_manual(job_id: int):
        return _handle_apply_job_manual(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/unapply")
    def unapply_job(job_id: int):
        return _handle_unapply_job(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/pipeline-apply-in-progress")
    def mark_pipeline_apply_in_progress(job_id: int):
        return _handle_mark_pipeline_apply_in_progress(
            request,
            deps=jobs_action_deps(),
            job_id=job_id,
        )

    @app.post("/jobs/<int:job_id>/reactivate")
    def reactivate_job(job_id: int):
        return _handle_reactivate_job(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/hide")
    def hide_job(job_id: int):
        return _handle_hide_job(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/unhide")
    def unhide_job(job_id: int):
        return _handle_unhide_job(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/delete")
    def delete_job(job_id: int):
        return _handle_delete_job(request, deps=jobs_action_deps(), job_id=job_id)

    @app.post("/jobs/<int:job_id>/mark-unavailable")
    def mark_job_unavailable(job_id: int):
        return _handle_mark_job_unavailable(request, deps=jobs_action_deps(), job_id=job_id)
