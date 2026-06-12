from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.models import Application, JobcenterReport, JobcenterReportItem
from app.services.application_context import ensure_applications_for_applied, get_report_candidates
from app.services.application_status import is_no_response
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user, get_or_create_profile_for_active_user

CreateReportStatus = Literal["created", "duplicate_draft", "empty", "invalid", "not_found"]


@dataclass(frozen=True)
class ReportPreflightIssue:
    field_keys: tuple[str, ...]
    rows_count: int


@dataclass(frozen=True)
class CreateReportDraftResult:
    status: CreateReportStatus
    report: JobcenterReport | None = None
    preflight_issue: ReportPreflightIssue | None = None


def get_profile_jobcenter_meta(db) -> dict[str, str]:
    profile = get_or_create_profile_for_active_user(db)
    full_name = (getattr(profile, "full_name", "") or "").strip()
    aktenzeichen = (getattr(profile, "jobcenter_aktenzeichen", "") or "").strip()
    return {
        "person_name": full_name or "Bewerber",
        "jobcenter_aktenzeichen": aktenzeichen or "-",
    }


def _report_queue_preflight_issue(
    candidates: list[Application],
) -> ReportPreflightIssue | None:
    missing_fields: set[str] = set()
    invalid_rows = 0

    for app_row in candidates:
        row_missing = False
        if not (app_row.unternehmen_name or "").strip():
            missing_fields.add("company")
            row_missing = True
        if not (app_row.stellenbeschreibung_title or "").strip():
            missing_fields.add("vacancy")
            row_missing = True
        try:
            art_value = int(app_row.art_der_bewerbung or 0)
        except (TypeError, ValueError):
            art_value = 0
        if art_value not in {1, 2, 3, 4}:
            missing_fields.add("application_type")
            row_missing = True
        if row_missing:
            invalid_rows += 1

    if not invalid_rows:
        return None

    ordered_fields = ("company", "vacancy", "application_type")
    return ReportPreflightIssue(
        field_keys=tuple(field for field in ordered_fields if field in missing_fields),
        rows_count=invalid_rows,
    )


def list_active_user_reports(db) -> list[JobcenterReport]:
    active_user = get_active_user(db)
    if not active_user:
        return []
    reports = (
        db.query(JobcenterReport)
        .filter(JobcenterReport.user_id == active_user.id)
        .all()
    )
    reports.sort(
        key=lambda report: (
            report.status == "sent",
            -(report.created_at.timestamp() if report.created_at else 0),
        )
    )
    return reports


def get_active_user_report(db, *, report_id: int) -> JobcenterReport | None:
    active_user = get_active_user(db)
    if not active_user:
        return None
    return (
        db.query(JobcenterReport)
        .filter(
            JobcenterReport.id == report_id,
            JobcenterReport.user_id == active_user.id,
        )
        .first()
    )


def list_report_items(
    db,
    *,
    report_id: int,
    newest_first: bool = False,
) -> list[JobcenterReportItem]:
    query = db.query(JobcenterReportItem).filter(JobcenterReportItem.report_id == report_id)
    if newest_first:
        query = query.order_by(JobcenterReportItem.bewerbungsdatum_snapshot.desc())
    return query.all()


def create_report_draft(db) -> CreateReportDraftResult:
    active_user = get_active_user(db)
    if not active_user:
        return CreateReportDraftResult(status="not_found")

    ensure_applications_for_applied(db)
    candidates = get_report_candidates(db)
    if not candidates:
        return CreateReportDraftResult(status="empty")

    preflight_issue = _report_queue_preflight_issue(candidates)
    if preflight_issue:
        return CreateReportDraftResult(status="invalid", preflight_issue=preflight_issue)

    existing_draft = (
        db.query(JobcenterReport)
        .filter(
            JobcenterReport.status != "sent",
            JobcenterReport.user_id == active_user.id,
        )
        .order_by(JobcenterReport.created_at.desc())
        .first()
    )
    if existing_draft:
        return CreateReportDraftResult(status="duplicate_draft", report=existing_draft)

    changed_count = 0
    new_count = 0
    for app_row in candidates:
        is_changed = bool(app_row.jobcenter_last_reported_at) and (
            (app_row.ergebnis or "") != (app_row.jobcenter_last_reported_ergebnis or "")
        )
        if is_changed:
            changed_count += 1
        else:
            new_count += 1

    profile_meta = get_profile_jobcenter_meta(db)
    report = JobcenterReport(
        user_id=active_user.id,
        status="draft",
        rows_count=len(candidates),
        new_count=new_count,
        changed_count=changed_count,
        person_name_snapshot=profile_meta["person_name"],
        jobcenter_aktenzeichen_snapshot=profile_meta["jobcenter_aktenzeichen"],
    )
    db.add(report)
    db.flush()

    for app_row in candidates:
        no_response = bool(is_no_response(app_row.bewerbungsdatum, app_row.ergebnis))
        is_changed = bool(app_row.jobcenter_last_reported_at) and (
            (app_row.ergebnis or "") != (app_row.jobcenter_last_reported_ergebnis or "")
        )
        db.add(
            JobcenterReportItem(
                report_id=report.id,
                application_id=app_row.id,
                bewerbungsdatum_snapshot=app_row.bewerbungsdatum,
                unternehmen_name_snapshot=app_row.unternehmen_name,
                unternehmen_city_snapshot=app_row.unternehmen_city,
                ansprechpartner_name_snapshot=app_row.ansprechpartner_name,
                ansprechpartner_kontakt_snapshot=app_row.ansprechpartner_kontakt,
                stellenbeschreibung_title_snapshot=app_row.stellenbeschreibung_title,
                art_der_bewerbung_snapshot=app_row.art_der_bewerbung,
                ergebnis_at_report=app_row.ergebnis or "",
                no_response_at_report=1 if no_response else 0,
                is_changed_snapshot=1 if is_changed else 0,
                previous_ergebnis_snapshot=app_row.jobcenter_last_reported_ergebnis or "",
            )
        )

    return CreateReportDraftResult(status="created", report=report)


def confirm_report(db, *, report_id: int) -> JobcenterReport | None:
    report = get_active_user_report(db, report_id=report_id)
    if not report:
        return None

    if report.status == "sent":
        return report

    now = utc_now_naive()
    items = list_report_items(db, report_id=report_id)
    app_ids = {item.application_id for item in items}
    apps_by_id: dict[int, Application] = {}
    if app_ids:
        apps = (
            db.query(Application)
            .filter(
                Application.id.in_(app_ids),
                Application.user_id == report.user_id,
            )
            .all()
        )
        apps_by_id = {app_row.id: app_row for app_row in apps}

    for item in items:
        app_row = apps_by_id.get(item.application_id)
        if not app_row:
            continue
        app_row.jobcenter_last_reported_at = now
        app_row.jobcenter_last_reported_ergebnis = item.ergebnis_at_report

    report.status = "sent"
    report.sent_at = now
    return report


def delete_report(db, *, report_id: int) -> bool:
    report = get_active_user_report(db, report_id=report_id)
    if not report:
        return False
    db.query(JobcenterReportItem).filter(
        JobcenterReportItem.report_id == report_id
    ).delete(synchronize_session=False)
    db.delete(report)
    return True
