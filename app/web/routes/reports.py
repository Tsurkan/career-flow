from urllib.parse import urlencode

from flask import Response, redirect, render_template, request, url_for

from app.db import SessionLocal
from app.models import JobcenterReport, JobcenterReportItem
from app.services.jobcenter_data import build_jobcenter_rows_from_snapshots
from app.services.jobcenter_pdf import build_jobcenter_pdf
from app.services.jobcenter_reports import (
    confirm_report,
    create_report_draft,
    delete_report,
    get_active_user_report,
    get_profile_jobcenter_meta,
    list_active_user_reports,
    list_report_items,
)
from app.i18n import T
from app.web.routes.common import _fmt_date_de, _safe_back_url


def _t(key: str) -> str:
    return T.get(key, key)


def _result_label(raw_ergebnis: str, *, no_response: bool) -> str:
    ergebnis = (raw_ergebnis or "").strip()
    if ergebnis == "reply":
        return _t("jobcenter.result.reply")
    if ergebnis == "interview":
        return _t("jobcenter.result.interview")
    if ergebnis == "offer":
        return _t("jobcenter.result.offer")
    if ergebnis == "rejected":
        return _t("jobcenter.result.rejected")
    if ergebnis == "follow_up_later":
        return _t("jobcenter.result.follow_up_later")
    if no_response:
        return _t("jobcenter.result.no_response_short")
    return _t("jobcenter.result.none")


def _art_label(art_value: int | None) -> str:
    if art_value in {1, 2, 3, 4}:
        return _t(f"jobcenter.art.{art_value}")
    return "-"


def _report_queue_preflight_notice(field_keys: tuple[str, ...], rows_count: int) -> str:
    fields = " / ".join(_t(f"jobcenter.reports.field.{field_key}") for field_key in field_keys)
    return _t("jobcenter.reports.notice.incomplete").format(
        fields=fields,
        count=rows_count,
    )


def _build_report_items_payload(
    report: JobcenterReport,
    items: list[JobcenterReportItem],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in items:
        no_response = bool(item.no_response_at_report)
        current_ergebnis = item.ergebnis_at_report or ""
        previous_ergebnis = item.previous_ergebnis_snapshot or ""
        rows.append(
            {
                "bewerbungsdatum": _fmt_date_de(item.bewerbungsdatum_snapshot),
                "unternehmen_name": item.unternehmen_name_snapshot or "-",
                "unternehmen_city": item.unternehmen_city_snapshot or "",
                "ansprechpartner_name": item.ansprechpartner_name_snapshot or "",
                "ansprechpartner_kontakt": item.ansprechpartner_kontakt_snapshot or "",
                "stellenbeschreibung_title": item.stellenbeschreibung_title_snapshot or "-",
                "art_label": _art_label(item.art_der_bewerbung_snapshot),
                "result_label": _result_label(current_ergebnis, no_response=no_response),
                "is_changed": bool(item.is_changed_snapshot),
                "previous_result_label": _result_label(previous_ergebnis, no_response=False)
                if previous_ergebnis
                else _t("jobcenter.result.empty"),
                "jobcenter_report_id": report.id,
            }
        )
    return rows


def _report_delete_confirm_text(*, report_id: int, is_draft: bool) -> str:
    if is_draft:
        return _t("jobcenter.reports.delete_confirm.draft").format(report_id=report_id)
    return _t("jobcenter.reports.delete_confirm.sent").format(report_id=report_id)


def _base_report_payload(report: JobcenterReport) -> dict[str, object]:
    is_draft = report.status != "sent"
    return {
        "id": report.id,
        "created_at": _fmt_date_de(report.created_at),
        "sent_at": _fmt_date_de(report.sent_at),
        "status": report.status,
        "rows_count": report.rows_count,
        "new_count": report.new_count,
        "changed_count": report.changed_count,
        "has_pdf": report.rows_count > 0,
        "is_draft": is_draft,
        "detail_url": f"/reports/history/{report.id}",
        "pdf_url": f"/reports/history/{report.id}/pdf",
        "confirm_url": f"/reports/history/{report.id}/confirm",
        "delete_url": f"/reports/history/{report.id}/delete",
        "delete_confirm": _report_delete_confirm_text(report_id=report.id, is_draft=is_draft),
    }


def _report_item_payload(report: JobcenterReport) -> dict[str, object]:
    payload = _base_report_payload(report)
    payload["detail_url"] = f"/reports/history/{report.id}"
    return payload


def _report_payload(report: JobcenterReport) -> dict[str, object]:
    payload = _base_report_payload(report)
    payload["back_url"] = "/reports/history"
    return payload


def _report_pdf_snapshot_rows(items: list[JobcenterReportItem]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in items:
        rows.append(
            {
                "bewerbungsdatum": item.bewerbungsdatum_snapshot,
                "unternehmen_name": item.unternehmen_name_snapshot or "",
                "unternehmen_city": item.unternehmen_city_snapshot or "",
                "ansprechpartner_name": item.ansprechpartner_name_snapshot or "",
                "ansprechpartner_kontakt": item.ansprechpartner_kontakt_snapshot or "",
                "stellenbeschreibung_title": item.stellenbeschreibung_title_snapshot or "",
                "art_der_bewerbung": item.art_der_bewerbung_snapshot,
                "ergebnis": item.ergebnis_at_report or "",
                "no_response": bool(item.no_response_at_report),
            }
        )
    return rows


def _profile_jobcenter_meta(db) -> dict[str, str]:
    return get_profile_jobcenter_meta(db)


def _report_filename_person(db, report: JobcenterReport | None = None) -> str:
    full_name = (getattr(report, "person_name_snapshot", "") or "").strip()
    if not full_name:
        full_name = _profile_jobcenter_meta(db).get("person_name", "Bewerber")
    if not full_name:
        return "Bewerber"

    parts = [part for part in full_name.replace(",", " ").split() if part]
    if not parts:
        return "Bewerber"
    return parts[-1]


def _jobcenter_pdf_meta(db, report: JobcenterReport) -> dict[str, str]:
    profile_meta = _profile_jobcenter_meta(db)
    report_person_name = (getattr(report, "person_name_snapshot", "") or "").strip()
    report_aktenzeichen = (
        getattr(report, "jobcenter_aktenzeichen_snapshot", "") or ""
    ).strip()
    return {
        "person_name": report_person_name or profile_meta["person_name"],
        "jobcenter_aktenzeichen": report_aktenzeichen or profile_meta["jobcenter_aktenzeichen"],
    }


def _report_download_filename(db, report: JobcenterReport) -> str:
    person = _report_filename_person(db, report=report)
    report_date = report.sent_at or report.created_at
    date_label = report_date.strftime("%d.%m.%Y") if report_date else "unbekannt"
    return f"Bewerbungstagebuch_{person}_{report.id}_{date_label}.pdf"


def register(app):
    @app.get("/reports/history")
    @app.get("/jobcenter/reports")
    def jobcenter_reports_page():
        db = SessionLocal()
        try:
            notice = request.args.get("notice", "")
            reports = list_active_user_reports(db)

            items = []
            draft_count = 0
            sent_count = 0
            for report in reports:
                if report.status == "sent":
                    sent_count += 1
                else:
                    draft_count += 1
                items.append(_report_item_payload(report))

            return render_template(
                "jobcenter_reports.html",
                items=items,
                notice=notice,
                total_reports=len(items),
                draft_count=draft_count,
                sent_count=sent_count,
            )
        finally:
            db.close()

    @app.get("/reports/history/<int:report_id>")
    @app.get("/jobcenter/reports/<int:report_id>")
    def jobcenter_reports_detail(report_id: int):
        db = SessionLocal()
        try:
            report = get_active_user_report(db, report_id=report_id)
            if not report:
                return _t("jobcenter.reports.error.not_found"), 404

            report_items = list_report_items(db, report_id=report_id, newest_first=True)
            items = _build_report_items_payload(report, report_items)
            return render_template(
                "jobcenter_report_detail.html",
                report=_report_payload(report),
                items=items,
                notice=request.args.get("notice", ""),
            )
        finally:
            db.close()

    @app.post("/reports/history/create")
    @app.post("/jobcenter/reports/create")
    def jobcenter_reports_create():
        db = SessionLocal()
        try:
            result = create_report_draft(db)
            if result.status == "not_found":
                return _t("jobcenter.reports.error.not_found"), 404
            if result.status == "empty":
                notice = _t("jobcenter.reports.notice.empty")
                back = _safe_back_url(request.referrer)
                if not request.referrer or back == url_for("jobs_list"):
                    back = "/reports/history"
                sep = "&" if "?" in back else "?"
                return redirect(f"{back}{sep}{urlencode({'notice': notice})}")
            if result.status == "invalid" and result.preflight_issue:
                preflight_notice = _report_queue_preflight_notice(
                    result.preflight_issue.field_keys,
                    result.preflight_issue.rows_count,
                )
                return redirect(url_for("jobcenter_page", notice=preflight_notice))
            if result.status == "duplicate_draft" and result.report:
                notice = _t("jobcenter.reports.notice.duplicate_draft").format(
                    report_id=result.report.id
                )
                return redirect(
                    f"/reports/history/{result.report.id}?{urlencode({'notice': notice})}"
                )

            db.commit()
            return redirect("/reports/history")
        finally:
            db.close()

    @app.get("/reports/history/<int:report_id>/pdf")
    @app.get("/jobcenter/reports/<int:report_id>/pdf")
    def jobcenter_reports_pdf(report_id: int):
        db = SessionLocal()
        try:
            report = get_active_user_report(db, report_id=report_id)
            if not report:
                return _t("jobcenter.reports.error.pdf_not_found"), 404

            items = list_report_items(db, report_id=report_id)
            if not items:
                return _t("jobcenter.reports.error.pdf_not_found"), 404

            pdf_rows = build_jobcenter_rows_from_snapshots(_report_pdf_snapshot_rows(items))
            pdf_meta = _jobcenter_pdf_meta(db, report)
            pdf = build_jobcenter_pdf(
                pdf_rows,
                person_name=pdf_meta["person_name"],
                jobcenter_aktenzeichen=pdf_meta["jobcenter_aktenzeichen"],
            )

            return Response(
                pdf,
                mimetype="application/pdf",
                headers={
                    "Content-Disposition": (
                        f'inline; filename="{_report_download_filename(db, report)}"'
                    )
                },
            )
        finally:
            db.close()

    @app.post("/reports/history/<int:report_id>/confirm")
    @app.post("/jobcenter/reports/<int:report_id>/confirm")
    def jobcenter_reports_confirm(report_id: int):
        db = SessionLocal()
        try:
            report = confirm_report(db, report_id=report_id)
            if not report:
                return _t("jobcenter.reports.error.not_found"), 404
            db.commit()

            return redirect("/reports/history")
        finally:
            db.close()

    @app.post("/reports/history/<int:report_id>/delete")
    @app.post("/jobcenter/reports/<int:report_id>/delete")
    def jobcenter_reports_delete(report_id: int):
        db = SessionLocal()
        try:
            deleted = delete_report(db, report_id=report_id)
            if not deleted:
                return _t("jobcenter.reports.error.not_found"), 404

            db.commit()

            return redirect("/reports/history")
        finally:
            db.close()
