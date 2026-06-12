from __future__ import annotations

from flask import redirect, render_template, request, url_for

from app.db import SessionLocal
from app.services.application_final_review import (
    build_final_review_payload,
    collect_final_review_confirm_form,
    confirm_final_review_sent,
)
from app.i18n import T


def _t(key: str) -> str:
    return T.get(key, key)


def register(app):
    @app.get("/applications/final-review/<int:job_id>")
    def applications_final_review(job_id: int):
        db = SessionLocal()
        try:
            payload = build_final_review_payload(db, job_id=job_id)
            if payload.get("not_found"):
                return _t("job.detail.errors.job_not_found"), 404
            return render_template("applications_final_review.html", review=payload)
        finally:
            db.close()

    @app.post("/applications/final-review/<int:job_id>/confirm")
    def applications_final_review_confirm(job_id: int):
        db = SessionLocal()
        try:
            ok, payload, error = confirm_final_review_sent(
                db,
                job_id=job_id,
                **collect_final_review_confirm_form(request.form),
            )
            if ok:
                db.commit()
                return redirect(url_for("jobs_waiting"))
            db.rollback()
            if payload.get("not_found"):
                return _t("job.detail.errors.job_not_found"), 404
            payload["form_error"] = error or "unknown"
            return render_template("applications_final_review.html", review=payload), 400
        finally:
            db.close()
