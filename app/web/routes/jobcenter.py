from flask import redirect, render_template, request, url_for

from app.db import SessionLocal
from app.services.jobcenter import (
    collect_manual_form_payload,
    create_manual_jobcenter_application,
    load_jobcenter_page_data,
    manual_form_state_from_args,
    update_jobcenter_application,
)
from app.i18n import T
from app.web.routes.common import _redirect_next


def _t(key: str) -> str:
    return T.get(key, key)


def _jobcenter_redirect_with_context(
    *,
    notice: str = "",
    open_manual: bool = False,
    manual_form: dict[str, str] | None = None,
):
    params: dict[str, str] = {}
    if notice:
        params["notice"] = notice
    if open_manual:
        params["open_manual"] = "1"
    if manual_form:
        for key, value in manual_form.items():
            if value:
                params[f"manual_{key}"] = value
    return redirect(url_for("jobcenter_page", **params))


def register(app):
    @app.get("/reports")
    @app.get("/jobcenter")
    def jobcenter_page():
        notice = request.args.get("notice", "")

        db = SessionLocal()
        try:
            data = load_jobcenter_page_data(db)
            manual_panel = manual_form_state_from_args(request.args, now_date_iso=data["now_date_iso"])
            return render_template(
                "jobcenter.html",
                items=data["items"],
                notice=notice,
                now_date_iso=data["now_date_iso"],
                manual_panel_open=manual_panel["open"],
                manual_form=manual_panel["values"],
            )
        finally:
            db.close()

    @app.post("/jobcenter/update/<int:app_id>")
    @app.post("/reports/update/<int:app_id>")
    def jobcenter_update(app_id: int):
        db = SessionLocal()
        try:
            app_row = update_jobcenter_application(db, app_id=app_id, form_payload=request.form)
            if not app_row:
                return _t("jobcenter.error.application_not_found"), 404

            db.commit()
            if request.form.get("next") or request.args.get("next"):
                return _redirect_next("jobcenter_page")
            return redirect(url_for("jobcenter_page"))
        finally:
            db.close()

    @app.post("/jobcenter/add")
    @app.post("/reports/add")
    def jobcenter_add_manual():
        form_payload = collect_manual_form_payload(request.form)
        if not form_payload["unternehmen_name"] or not form_payload["stellenbeschreibung_title"]:
            return _jobcenter_redirect_with_context(
                notice=_t("jobcenter.add.notice.required"),
                open_manual=True,
                manual_form=form_payload,
            )

        db = SessionLocal()
        try:
            create_manual_jobcenter_application(db, form_payload=form_payload)
            db.commit()
        finally:
            db.close()

        if request.form.get("next") or request.args.get("next"):
            return _redirect_next("jobcenter_page")
        return redirect(url_for("jobcenter_page"))
