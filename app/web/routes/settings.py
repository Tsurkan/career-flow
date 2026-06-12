from flask import redirect, render_template, request, url_for

from app.db import SessionLocal
from app.services.settings import (
    build_search_settings_context,
    collect_filter_settings_form,
    collect_scoring_settings_form,
    collect_search_settings_form,
    parse_scoring_terms_action,
    save_filter_settings_action,
    save_scoring_settings_action,
    save_search_settings_action,
)


def register(app):
    def _render_search_settings(db, *, notice: str = "", form_values: dict[str, str] | None = None, status_code: int = 200):
        return (
            render_template(
                "search_settings.html",
                **build_search_settings_context(
                    db,
                    form_values=form_values,
                    notice=notice,
                ),
            ),
            status_code,
        )

    @app.get("/settings")
    def settings_home():
        return redirect(url_for("search_settings_page"))

    @app.get("/settings/search")
    def search_settings_page():
        db = SessionLocal()
        try:
            notice = (request.args.get("notice") or "").strip()
            return _render_search_settings(db, notice=notice)
        finally:
            db.close()

    @app.post("/settings/search")
    def search_settings_save():
        db = SessionLocal()
        try:
            save_search_settings_action(
                db,
                **collect_search_settings_form(request.form),
            )
        finally:
            db.close()

        return redirect(url_for("search_settings_page"))

    @app.post("/settings/filters")
    def search_filters_save():
        form_payload = collect_filter_settings_form(request.form)
        db = SessionLocal()
        try:
            try:
                save_filter_settings_action(
                    db,
                    **form_payload,
                )
            except ValueError:
                return _render_search_settings(
                    db,
                    notice="filters_invalid",
                    form_values={
                        "exclude_terms": form_payload["exclude_terms_raw"],
                        "exclude_partial_terms": form_payload["exclude_partial_terms_raw"],
                    },
                    status_code=400,
                )
        finally:
            db.close()
        return redirect(url_for("search_settings_page", notice="filters_saved"))

    @app.post("/settings/scoring")
    def search_scoring_save():
        form_payload = collect_scoring_settings_form(request.form)

        db = SessionLocal()
        try:
            try:
                bonus_terms, penalty_terms = parse_scoring_terms_action(
                    **form_payload,
                )
            except ValueError:
                return _render_search_settings(
                    db,
                    notice="scoring_invalid",
                    form_values={
                        "score_bonus_terms": form_payload["score_bonus_terms_raw"],
                        "score_penalty_terms": form_payload["score_penalty_terms_raw"],
                    },
                    status_code=400,
                )
            save_scoring_settings_action(
                db,
                bonus_terms=bonus_terms,
                penalty_terms=penalty_terms,
            )
        finally:
            db.close()
        return redirect(url_for("search_settings_page", notice="scoring_saved"))
