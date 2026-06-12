import unittest
import json
from datetime import timedelta
from pathlib import Path
import uuid
from unittest.mock import patch

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.config import settings
from app.main import app
from app.models import (
    Application,
    CandidateDocument,
    CandidateProfile,
    User,
    ApplicationDraft,
    ApplicationPipeline,
    JobcenterReport,
    Job,
    JobAction,
    CompanyAlias,
    CompanyProfile,
    JobContact,
    JobSource,
    UserJob,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    PIPELINE_STATUS_DRAFT_READY,
    PIPELINE_STATUS_ENRICHED,
    PIPELINE_STATUS_FAILED,
    PIPELINE_STATUS_NEW,
    PIPELINE_STATUS_REVIEWED,
)
import app.services.application_pipeline as pipeline_service
import app.services.application_pipeline_enrichment as pipeline_enrichment_service
import app.services.application_pipeline_listing as pipeline_listing_service
import app.services.application_lifecycle_views as lifecycle_views_service
import app.services.application_context as application_context_service
import app.services.job_detail_view as job_detail_view_service
import app.services.jobs_actions as jobs_actions_service
import app.services.jobs_discovery_feed as jobs_discovery_feed_service
from app.services.application_pipeline import (
    add_job_to_pipeline,
    add_job_to_pipeline_checked,
    clear_applied_artifacts,
    collect_manual_pipeline_job_form,
    collect_pipeline_enrich_filters,
    collect_pipeline_remove_form,
    create_manual_job_and_add_pipeline,
    list_pipeline_items,
    mark_job_as_applied,
    mark_job_as_unapplied,
    PipelineAddError,
    PIPELINE_ADD_ERROR_JOB_NOT_FOUND,
    PIPELINE_ADD_ERROR_MANUAL_DESCRIPTION_REQUIRED,
    promote_pipeline_item_to_enriched_if_needed,
    return_pipeline_to_draft_ready_for_job,
)
from app.services.application_lifecycle_views import (
    list_processed_items,
    list_waiting_items,
    load_jobcenter_page_data,
)
from app.services.company_profiles import save_company_profile_for_job
from app.services.application_context import (
    get_report_candidates,
    load_applications_jobs_context,
)
from app.services.jobs_workspace_views import build_jobs_base_query
from app.services.jobs_discovery_feed import build_jobs_feed_page
from app.services.job_detail_view import build_job_detail_payload
from app.services.normalize import make_fingerprint
from app.services.resume_builder import save_builder_payload
from app.services.time_utils import utc_now_naive
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.user_context import get_active_user, get_or_create_profile_for_user
import app.web.routes.applications_pipeline as pipeline_routes
import app.web.routes.applications_drafts as drafts_routes
import app.web.routes.jobs as jobs_routes
import app.web.routes.jobcenter as jobcenter_routes
import app.web.routes.reports as reports_routes
from tests.db_testkit import build_test_sessionmaker


def _insert_job(db, *, source: str = "ba", title: str = "Backend Engineer", city: str = "Berlin") -> Job:
    now = utc_now_naive()
    company = f"ACME {source}"
    fp = make_fingerprint(company, f"{title} {source}")
    job = Job(
        source=source,
        external_id=f"ext-{source}-{title.lower().replace(' ', '-')}",
        fingerprint=fp,
        title=title,
        company_name=company,
        company_city=city,
        company_site=None,
        location_text=city,
        country="DE",
        is_remote=0,
        distance_km=None,
        url=f"https://example.org/{source}/{title.lower().replace(' ', '-')}",
        description_text="desc",
        description_html=None,
        salary_text=None,
        source_meta_json=None,
        language_guess="de",
        seniority_guess="mid",
        employment_type_guess=None,
        tags_json=None,
        score=10.0,
        published_at=now,
        first_seen_at=now,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    owner = db.query(User).order_by(User.id.asc()).first()
    if owner is None:
        owner = User(name="Test User", jobcenter_aktenzeichen="1004", is_active=1)
        db.add(owner)
        db.commit()
        db.refresh(owner)
    if (
        db.query(UserJob.id)
        .filter(UserJob.user_id == owner.id, UserJob.job_id == job.id)
        .first()
        is None
    ):
        db.add(UserJob(user_id=owner.id, job_id=job.id, score=10.0, is_excluded=0))
        db.commit()
    return job


def _sample_llm_review_json() -> str:
    payload = {
        "schema_version": "llm_prompt_contract_v1",
        "resume_output": {
            "headline": "Python Backend Engineer",
            "personal_data": ["Standort: Berlin"],
            "summary": [
                "Python Backend Engineer mit Fokus auf APIs, PostgreSQL, Docker und produktionsnahe Automatisierung."
            ],
            "skills": ["Python", "FastAPI", "Docker", "Git"],
            "experience": [
                {
                    "date": "2021 - 2024",
                    "title": "Backend Engineer",
                    "subtitle": "ACME",
                    "bullets": [
                        "Entwicklung und Betrieb von Backend-Services mit Python.",
                        "Zusammenarbeit mit Produkt und Technik bei neuen Features.",
                    ],
                }
            ],
            "projects": [],
            "education": [],
            "languages": ["Deutsch B2", "Englisch C1"],
            "soft_skills": ["Klare Kommunikation"],
            "courses_certificates": [],
            "links": ["GitHub: https://github.com/example"],
        },
        "letter_output": {
            "opening": ["mit großem Interesse habe ich Ihre Ausschreibung gelesen."],
            "body_fit": ["Mein Backend-Fokus passt gut zu Ihrer Rolle."],
            "body_gap": ["Wo Themen darüber hinausgehen, bleibe ich bewusst bei belegbaren Aussagen."],
            "closing": ["Gerne erläutere ich meine Motivation und Erfahrung persönlich."],
        },
        "blocked_claims": [],
        "questions": [],
        "documents_plan": [
            {"subject_key": "cv", "short_label": "Lebenslauf", "required": True, "detail": ""},
            {"subject_key": "cover_letter", "short_label": "Anschreiben", "required": True, "detail": ""},
        ],
        "growth_plan": [],
    }
    return json.dumps(payload, ensure_ascii=False)


def _active_user_id(db) -> int:
    return int(get_active_user(db).id)


class ApplicationPipelineServiceTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_add_job_to_pipeline_idempotent(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba")
            item1, created1 = add_job_to_pipeline(db, job.id, created_by="test")
            item2, created2 = add_job_to_pipeline(db, job.id, created_by="test")

            self.assertTrue(created1)
            self.assertFalse(created2)
            self.assertEqual(item1.id, item2.id)
            self.assertEqual(item1.status, PIPELINE_STATUS_NEW)
            self.assertEqual(
                db.query(ApplicationPipeline).filter(ApplicationPipeline.job_id == job.id).count(),
                1,
            )
        finally:
            db.close()

    def test_delete_job_action_removes_active_pipeline_row(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Delete Pipeline Row")
            item, created = add_job_to_pipeline(db, job.id, created_by="test")
            self.assertTrue(created)
            item_id = int(item.id)

            ok = jobs_actions_service.delete_job_action(db, job_id=job.id)
            db.commit()

            self.assertTrue(ok)
            self.assertIsNone(
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.id == item_id)
                .first()
            )
            self.assertIsNotNone(
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job.id,
                    JobAction.action_type == "deleted",
                )
                .first()
            )
        finally:
            db.close()

    def test_delete_job_action_keeps_applied_pipeline_row_protected(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Applied Delete Protected")
            item, created = add_job_to_pipeline(db, job.id, created_by="test")
            self.assertTrue(created)
            item.status = PIPELINE_STATUS_APPLIED
            item_id = int(item.id)
            db.commit()

            ok = jobs_actions_service.delete_job_action(db, job_id=job.id)
            db.commit()

            self.assertFalse(ok)
            self.assertIsNotNone(
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.id == item_id)
                .first()
            )
            self.assertIsNone(
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job.id,
                    JobAction.action_type == "deleted",
                )
                .first()
            )
        finally:
            db.close()

    def test_pipeline_listing_hides_stale_deleted_pipeline_rows(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Stale Deleted Pipeline")
            item, created = add_job_to_pipeline(db, job.id, created_by="test")
            self.assertTrue(created)
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=_active_user_id(db),
                    action_type="deleted",
                    action_at=utc_now_naive(),
                )
            )
            db.commit()

            self.assertEqual([], list_pipeline_items(db, include_applied=True))
            self.assertEqual(0, pipeline_service.count_pipeline_items(db, include_applied=True))
            self.assertEqual([], pipeline_service.list_pipeline_item_ids(db, include_applied=True))
            self.assertIsNotNone(
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.id == int(item.id))
                .first()
            )
        finally:
            db.close()

    def test_job_detail_next_action_text_uses_i18n_payload(self):
        job = Job(source="ba")

        payload = job_detail_view_service.job_detail_next_action_meta(
            job=job,
            pipeline_status="",
            pipeline_has_draft=False,
        )

        self.assertEqual(payload["next_action_title"], "Добавь вакансию в pipeline")
        self.assertEqual(
            payload["next_action_hint"],
            "После этого откроется рабочий процесс: enrichment, draft, review и apply.",
        )

    def test_pipeline_listing_next_step_text_uses_i18n_payload(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Pipeline I18n")
            add_job_to_pipeline(db, job.id, created_by="test")

            rows = list_pipeline_items(db, source="ba")

            self.assertEqual(1, len(rows))
            self.assertEqual(rows[0]["next_step_label"], "Создать draft")
            self.assertEqual(rows[0]["primary_title"], "Открыть вакансию в новой вкладке")
        finally:
            db.close()

    def test_pipeline_status_label_uses_i18n_payload(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Pipeline Status I18n")
            add_job_to_pipeline(db, job.id, created_by="test")

            rows = list_pipeline_items(db, source="ba")

            self.assertEqual(1, len(rows))
            self.assertEqual(rows[0]["status"], PIPELINE_STATUS_NEW)
            self.assertEqual(rows[0]["status_label"], "Новый")
        finally:
            db.close()

    def test_pipeline_listing_shows_active_user_company_application_history(self):
        db = self.Session()
        try:
            user_id = _active_user_id(db)
            previous = _insert_job(db, source="ba", title="Previous Backend")
            previous.company_name = "HistoryCo GmbH"
            current = _insert_job(db, source="arbeitnow", title="Current Backend")
            current.company_name = "HistoryCo"
            other_company = _insert_job(db, source="jooble", title="Other Company")
            other_company.company_name = "OtherCo"
            db.commit()
            db.add(
                Application(
                    job_id=previous.id,
                    user_id=user_id,
                    bewerbungsdatum=utc_now_naive() - timedelta(days=3),
                    unternehmen_name="HistoryCo GmbH",
                    unternehmen_city="Berlin",
                    stellenbeschreibung_title=previous.title,
                    art_der_bewerbung=3,
                    ergebnis="interview",
                )
            )
            other_user = User(name="Other User", is_active=0)
            db.add(other_user)
            db.commit()
            db.add(
                Application(
                    job_id=other_company.id,
                    user_id=other_user.id,
                    bewerbungsdatum=utc_now_naive() - timedelta(days=1),
                    unternehmen_name="HistoryCo GmbH",
                    unternehmen_city="Berlin",
                    stellenbeschreibung_title=other_company.title,
                    art_der_bewerbung=3,
                    ergebnis="rejected",
                )
            )
            add_job_to_pipeline(db, current.id, created_by="test")

            rows = list_pipeline_items(db, source="arbeitnow")

            self.assertEqual(1, len(rows))
            self.assertEqual(1, rows[0]["company_history_count"])
            self.assertEqual(previous.id, rows[0]["company_history"][0]["job_id"])
            self.assertEqual("interview", rows[0]["company_history"][0]["status_label"])
        finally:
            db.close()

    def test_jobs_feed_and_detail_include_company_application_history(self):
        db = self.Session()
        try:
            user_id = _active_user_id(db)
            previous = _insert_job(db, source="ba", title="Past Frontend")
            previous.company_name = "FeedCo AG"
            current = _insert_job(db, source="arbeitnow", title="Fresh Frontend")
            current.company_name = "FeedCo"
            db.commit()
            db.add(
                Application(
                    job_id=previous.id,
                    user_id=user_id,
                    bewerbungsdatum=utc_now_naive() - timedelta(days=2),
                    unternehmen_name="FeedCo AG",
                    unternehmen_city="Hamburg",
                    stellenbeschreibung_title=previous.title,
                    art_der_bewerbung=4,
                    ergebnis=None,
                )
            )
            db.commit()

            q = build_jobs_base_query(
                db,
                user_id=user_id,
                search_text="",
                show_excluded=True,
                source_filters=[],
                source_filters_all=True,
                show_hidden=True,
                show_inactive=True,
                show_online=True,
                inactive_cutoff=utc_now_naive() - timedelta(days=30),
            ).filter(Job.id == current.id)
            feed = build_jobs_feed_page(
                db,
                q=q,
                inactive_cutoff=utc_now_naive() - timedelta(days=30),
                page=1,
                page_size=10,
                sort_by="date",
            )
            detail, _related_cities = build_job_detail_payload(
                db,
                current,
                tags=[],
                applied=False,
            )

            self.assertEqual(1, feed["items"][0]["company_history_count"])
            self.assertEqual(previous.id, feed["items"][0]["company_history"][0]["job_id"])
            self.assertEqual("Отклик отправлен", detail["company_history"][0]["status_label"])
            self.assertEqual(previous.id, detail["company_history"][0]["job_id"])
        finally:
            db.close()

    def test_company_profile_alias_expands_application_history_matching(self):
        db = self.Session()
        try:
            user_id = _active_user_id(db)
            previous = _insert_job(db, source="ba", title="Past Alias Role")
            previous.company_name = "AliasCo Deutschland"
            current = _insert_job(db, source="arbeitnow", title="Current Alias Role")
            current.company_name = "AliasCo Group"
            db.commit()
            db.add(
                Application(
                    job_id=previous.id,
                    user_id=user_id,
                    bewerbungsdatum=utc_now_naive() - timedelta(days=9),
                    unternehmen_name="AliasCo Deutschland",
                    unternehmen_city="Berlin",
                    stellenbeschreibung_title=previous.title,
                    art_der_bewerbung=3,
                    ergebnis="reply",
                )
            )
            db.commit()

            profile, error = save_company_profile_for_job(
                db,
                job_id=current.id,
                notes="Portal account exists",
                aliases_text="AliasCo Deutschland",
            )
            db.commit()
            detail, _related_cities = build_job_detail_payload(db, current, tags=[], applied=False)

            self.assertIsNone(error)
            self.assertIsNotNone(profile)
            self.assertEqual(1, db.query(CompanyProfile).count())
            self.assertGreaterEqual(db.query(CompanyAlias).count(), 2)
            self.assertEqual("Portal account exists", detail["company_profile"]["notes"])
            self.assertEqual(1, detail["company_history_count"])
            self.assertEqual(previous.id, detail["company_history"][0]["job_id"])
        finally:
            db.close()

    def test_waiting_follow_up_nudges_use_7_and_14_day_thresholds(self):
        db = self.Session()
        try:
            user_id = _active_user_id(db)
            now = utc_now_naive()
            day_6 = _insert_job(db, source="ba", title="Six Day Waiting")
            day_7 = _insert_job(db, source="arbeitnow", title="Seven Day Waiting")
            day_14 = _insert_job(db, source="jooble", title="Fourteen Day Waiting")
            for job, days in ((day_6, 6), (day_7, 7), (day_14, 14)):
                db.add(
                    Application(
                        job_id=job.id,
                        user_id=user_id,
                        bewerbungsdatum=now - timedelta(days=days),
                        unternehmen_name=job.company_name,
                        unternehmen_city=job.company_city,
                        stellenbeschreibung_title=job.title,
                        art_der_bewerbung=3,
                        ergebnis=None,
                    )
                )
            db.commit()

            rows = {row["title"]: row for row in list_waiting_items(db)}

            self.assertEqual("Проверить входящие", rows["Six Day Waiting"]["follow_up_label"])
            self.assertEqual("Сделать follow-up", rows["Seven Day Waiting"]["follow_up_label"])
            self.assertEqual("warn", rows["Seven Day Waiting"]["follow_up_state"])
            self.assertEqual("Повторный follow-up", rows["Fourteen Day Waiting"]["follow_up_label"])
            self.assertEqual("danger", rows["Fourteen Day Waiting"]["follow_up_state"])
        finally:
            db.close()

    def test_waiting_item_text_uses_i18n_payload(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Waiting I18n")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=_active_user_id(db),
                    bewerbungsdatum=utc_now_naive(),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    quelle=job.source,
                    link=job.url,
                    ergebnis="",
                )
            )
            db.commit()

            rows = list_waiting_items(db)

            self.assertEqual(1, len(rows))
            self.assertEqual(rows[0]["active_status_label"], "Ждем ответа")
            self.assertEqual(rows[0]["follow_up_label"], "Свежий отклик")
            self.assertEqual(rows[0]["next_step"], "Ждать ответ и мониторить входящие.")
        finally:
            db.close()

    def test_lifecycle_external_links_reject_unsafe_urls(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="custom", title="Unsafe Lifecycle Link")
            job.url = "http://127.0.0.1:5000/private"
            db.add(
                Application(
                    job_id=job.id,
                    user_id=_active_user_id(db),
                    bewerbungsdatum=utc_now_naive(),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    quelle=job.source,
                    link="javascript:alert(1)",
                    ergebnis="reply",
                )
            )
            db.commit()

            waiting_rows = list_waiting_items(db)
            jobcenter_rows = list(load_jobcenter_page_data(db).get("items") or [])

            self.assertEqual(1, len(waiting_rows))
            self.assertEqual("", waiting_rows[0]["link"])
            self.assertEqual(1, len(jobcenter_rows))
            self.assertEqual("", jobcenter_rows[0]["link"])
        finally:
            db.close()

    def test_add_job_to_pipeline_prefers_active_user_row_over_legacy_null(self):
        db = self.Session()
        original_active_user_id = pipeline_service.get_active_user_id
        try:
            active_user = User(name="Pipeline Active User", jobcenter_aktenzeichen="2000", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            pipeline_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(db, source="ba", title="Pipeline Legacy Priority")
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=None,
                    status=PIPELINE_STATUS_NEW,
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="active",
                )
            )
            db.commit()

            item, created = add_job_to_pipeline(db, job.id, created_by="test")
            self.assertFalse(created)
            self.assertEqual(int(active_user.id), int(getattr(item, "user_id", 0) or 0))
            self.assertEqual(PIPELINE_STATUS_REVIEWED, str(getattr(item, "status", "") or ""))
        finally:
            pipeline_service.get_active_user_id = original_active_user_id
            db.close()

    def test_add_job_to_pipeline_ignores_legacy_null_row(self):
        db = self.Session()
        original_active_user_id = pipeline_service.get_active_user_id
        try:
            active_user = User(name="Pipeline Active User", jobcenter_aktenzeichen="2000", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            pipeline_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(db, source="ba", title="Pipeline Legacy Ignored")
            legacy_item = ApplicationPipeline(
                job_id=job.id,
                user_id=None,
                status=PIPELINE_STATUS_REVIEWED,
                created_by="legacy",
            )
            db.add(legacy_item)
            db.commit()
            db.refresh(legacy_item)

            item, created = add_job_to_pipeline(db, job.id, created_by="test")

            self.assertTrue(created)
            self.assertNotEqual(legacy_item.id, item.id)
            self.assertEqual(int(active_user.id), int(getattr(item, "user_id", 0) or 0))
            self.assertEqual(PIPELINE_STATUS_NEW, str(getattr(item, "status", "") or ""))
            unchanged_legacy = db.query(ApplicationPipeline).filter_by(id=legacy_item.id).first()
            self.assertIsNotNone(unchanged_legacy)
            self.assertIsNone(unchanged_legacy.user_id)
            self.assertEqual(PIPELINE_STATUS_REVIEWED, unchanged_legacy.status)
        finally:
            pipeline_service.get_active_user_id = original_active_user_id
            db.close()

    def test_mark_job_as_applied_prefers_active_user_application_over_legacy_null(self):
        db = self.Session()
        original_active_user_id = pipeline_service.get_active_user_id
        try:
            active_user = User(name="Apply Active User", jobcenter_aktenzeichen="2001", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            pipeline_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(db, source="ba", title="Applied Legacy Priority")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=None,
                    unternehmen_name="Legacy Company",
                    unternehmen_city="Legacy City",
                    stellenbeschreibung_title="Legacy Title",
                    art_der_bewerbung=4,
                    quelle="legacy",
                    link="https://legacy.example.org",
                )
            )
            db.add(
                Application(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    unternehmen_name="Active Old",
                    unternehmen_city="Old City",
                    stellenbeschreibung_title="Old Title",
                    art_der_bewerbung=4,
                    quelle="legacy",
                    link="https://legacy.example.org",
                )
            )
            db.commit()

            ok = mark_job_as_applied(
                db,
                job_id=job.id,
                create_pipeline_if_missing=False,
                refresh_existing_application=True,
            )
            db.commit()
            self.assertTrue(ok)

            active_row = (
                db.query(Application)
                .filter(
                    Application.job_id == job.id,
                    Application.user_id == int(active_user.id),
                )
                .first()
            )
            legacy_row = (
                db.query(Application)
                .filter(
                    Application.job_id == job.id,
                    Application.user_id.is_(None),
                )
                .first()
            )
            self.assertIsNotNone(active_row)
            self.assertIsNotNone(legacy_row)
            self.assertEqual(job.company_name, active_row.unternehmen_name)
            self.assertEqual(job.title, active_row.stellenbeschreibung_title)
            self.assertEqual("Legacy Company", legacy_row.unternehmen_name)
            self.assertEqual("Legacy Title", legacy_row.stellenbeschreibung_title)
        finally:
            pipeline_service.get_active_user_id = original_active_user_id
            db.close()

    def test_pipeline_existing_job_actions_reject_jobs_not_assigned_to_active_user(self):
        db = self.Session()
        token = None
        try:
            owner_user = User(name="Pipeline Owner User", jobcenter_aktenzeichen="2003", is_active=1)
            active_user = User(name="Pipeline Other User", jobcenter_aktenzeichen="2004", is_active=0)
            db.add_all([owner_user, active_user])
            db.commit()
            db.refresh(owner_user)
            db.refresh(active_user)

            job = _insert_job(db, source="ba", title="Pipeline Unassigned Job")
            db.commit()
            job_id = int(job.id)

            token = set_current_ingest_user_id(int(active_user.id))
            with self.assertRaises(ValueError):
                add_job_to_pipeline(db, job_id, created_by="test")
            with self.assertRaises(PipelineAddError) as ctx:
                add_job_to_pipeline_checked(db, job_id, created_by="test")
            self.assertEqual(ctx.exception.code, PIPELINE_ADD_ERROR_JOB_NOT_FOUND)
            self.assertFalse(mark_job_as_applied(db, job_id=job_id))
            self.assertFalse(mark_job_as_unapplied(db, job_id=job_id))

            self.assertIsNone(
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id, ApplicationPipeline.user_id == int(active_user.id))
                .first()
            )
            self.assertIsNone(
                db.query(Application)
                .filter(Application.job_id == job_id, Application.user_id == int(active_user.id))
                .first()
            )
        finally:
            if token is not None:
                reset_current_ingest_user_id(token)
            db.close()

    @patch("app.services.application_pipeline_enrichment.enrich_job_from_url")
    def test_pipeline_actions_ignore_active_pipeline_without_user_job_assignment(self, mock_enrich):
        db = self.Session()
        original_active_user_id = pipeline_service.get_active_user_id
        original_enrichment_active_user_id = pipeline_enrichment_service.get_active_user_id
        try:
            active_user = User(name="Pipeline Orphan Active", jobcenter_aktenzeichen="2005", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            active_user_id = int(active_user.id)
            pipeline_service.get_active_user_id = lambda _db: active_user_id
            pipeline_enrichment_service.get_active_user_id = lambda _db: active_user_id

            job = _insert_job(db, source="ba", title="Pipeline Orphan UserJob")
            job_id = int(job.id)
            db.query(UserJob).filter(UserJob.job_id == job_id).delete()
            orphan_item = ApplicationPipeline(
                job_id=job_id,
                user_id=active_user_id,
                status=PIPELINE_STATUS_NEW,
                created_by="legacy-active-without-user-job",
            )
            db.add(orphan_item)
            db.commit()
            db.refresh(orphan_item)

            self.assertFalse(mark_job_as_applied(db, job_id=job_id))
            self.assertFalse(mark_job_as_unapplied(db, job_id=job_id))
            item, _changed, error = pipeline_service.set_pipeline_process_status_for_job(
                db,
                job_id=job_id,
                target_status=PIPELINE_STATUS_ENRICHED,
            )
            self.assertIsNone(item)
            self.assertEqual("pipeline item not found", error)
            enrich_result = pipeline_enrichment_service.enrich_pipeline_item_job(db, int(orphan_item.id))
            self.assertFalse(enrich_result.get("ok"))
            self.assertEqual("pipeline item not found", enrich_result.get("error"))
            mock_enrich.assert_not_called()
        finally:
            pipeline_service.get_active_user_id = original_active_user_id
            pipeline_enrichment_service.get_active_user_id = original_enrichment_active_user_id
            db.close()

    def test_pipeline_listing_uses_active_rows_and_ignores_legacy_null(self):
        db = self.Session()
        original_pipeline_active_user_id = pipeline_service.get_active_user_id
        original_listing_active_user_id = pipeline_listing_service.get_active_user_id
        try:
            active_user = User(name="Listing Active User", jobcenter_aktenzeichen="2100", is_active=1)
            other_user = User(name="Listing Other User", jobcenter_aktenzeichen="2101", is_active=0)
            db.add(active_user)
            db.add(other_user)
            db.commit()
            db.refresh(active_user)
            db.refresh(other_user)

            pipeline_service.get_active_user_id = lambda _db: int(active_user.id)
            pipeline_listing_service.get_active_user_id = lambda _db: int(active_user.id)

            job_mixed = _insert_job(db, source="ba", title="Listing Mixed Job")
            job_legacy_only = _insert_job(db, source="ba", title="Listing Legacy Only Job")
            job_foreign_only = _insert_job(db, source="ba", title="Listing Foreign Only Job")
            db.add(
                ApplicationPipeline(
                    job_id=job_mixed.id,
                    user_id=None,
                    status=PIPELINE_STATUS_NEW,
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationPipeline(
                    job_id=job_mixed.id,
                    user_id=int(active_user.id),
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="active",
                )
            )
            db.add(
                ApplicationPipeline(
                    job_id=job_legacy_only.id,
                    user_id=None,
                    status=PIPELINE_STATUS_ENRICHED,
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationPipeline(
                    job_id=job_foreign_only.id,
                    user_id=int(other_user.id),
                    status=PIPELINE_STATUS_DRAFT_READY,
                    created_by="foreign",
                )
            )
            db.commit()

            rows = list_pipeline_items(db, include_applied=True)
            self.assertEqual(1, len(rows))
            by_job = {int(row["job_id"]): row for row in rows}

            self.assertIn(job_mixed.id, by_job)
            self.assertNotIn(job_legacy_only.id, by_job)
            self.assertNotIn(job_foreign_only.id, by_job)
            self.assertEqual(PIPELINE_STATUS_REVIEWED, by_job[job_mixed.id]["status"])

            reviewed_rows = list_pipeline_items(db, status=PIPELINE_STATUS_REVIEWED, include_applied=True)
            self.assertEqual(1, len(reviewed_rows))
            self.assertEqual(job_mixed.id, int(reviewed_rows[0]["job_id"]))

            new_rows = list_pipeline_items(db, status=PIPELINE_STATUS_NEW, include_applied=True)
            self.assertEqual(0, len(new_rows))

            self.assertEqual(1, pipeline_service.count_pipeline_items(db, include_applied=True))
            item_ids = pipeline_service.list_pipeline_item_ids(db, include_applied=True)
            self.assertEqual(1, len(item_ids))
            self.assertEqual(len(set(item_ids)), 1)
            self.assertEqual(
                1,
                db.query(ApplicationPipeline)
                .filter(
                    ApplicationPipeline.id.in_(item_ids),
                    ApplicationPipeline.job_id == job_mixed.id,
                    ApplicationPipeline.user_id == int(active_user.id),
                )
                .count(),
            )
        finally:
            pipeline_service.get_active_user_id = original_pipeline_active_user_id
            pipeline_listing_service.get_active_user_id = original_listing_active_user_id
            db.close()

    def test_pipeline_listing_ignores_active_pipeline_without_user_job_assignment(self):
        db = self.Session()
        original_listing_active_user_id = pipeline_listing_service.get_active_user_id
        try:
            active_user = User(name="Listing Orphan Active", jobcenter_aktenzeichen="2102", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            active_user_id = int(active_user.id)
            pipeline_listing_service.get_active_user_id = lambda _db: active_user_id

            job = _insert_job(db, source="ba", title="Listing Orphan Pipeline")
            job_id = int(job.id)
            db.query(UserJob).filter(UserJob.job_id == job_id).delete()
            db.add(
                ApplicationPipeline(
                    job_id=job_id,
                    user_id=active_user_id,
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="orphan",
                )
            )
            db.commit()

            self.assertEqual([], list_pipeline_items(db, include_applied=True))
            self.assertEqual(0, pipeline_service.count_pipeline_items(db, include_applied=True))
            self.assertEqual([], pipeline_service.list_pipeline_item_ids(db, include_applied=True))
        finally:
            pipeline_listing_service.get_active_user_id = original_listing_active_user_id
            db.close()

    def test_pipeline_listing_marks_overdue_sla_nudges(self):
        db = self.Session()
        try:
            user_id = _active_user_id(db)
            job = _insert_job(db, source="ba", title="SLA overdue draft")
            item = ApplicationPipeline(
                job_id=job.id,
                user_id=user_id,
                status=PIPELINE_STATUS_DRAFT_READY,
                created_by="test",
            )
            db.add(item)
            db.commit()
            old = utc_now_naive() - timedelta(hours=50)
            item.updated_at = old
            db.commit()

            rows = list_pipeline_items(db, status=PIPELINE_STATUS_DRAFT_READY, include_applied=True)

            self.assertEqual(1, len(rows))
            self.assertTrue(rows[0]["sla"]["requires_action"])
            self.assertEqual("warn", rows[0]["sla"]["state"])
            self.assertGreaterEqual(rows[0]["sla"]["age_hours"], 48)
            self.assertIn("50", rows[0]["sla"]["label"])
        finally:
            db.close()

    def test_lifecycle_views_prefer_active_rows_and_dedupe_per_job(self):
        db = self.Session()
        original_lifecycle_active_user_id = lifecycle_views_service.get_active_user_id
        try:
            active_user = User(name="Lifecycle Active User", jobcenter_aktenzeichen="2200", is_active=1)
            other_user = User(name="Lifecycle Other User", jobcenter_aktenzeichen="2201", is_active=0)
            db.add(active_user)
            db.add(other_user)
            db.commit()
            db.refresh(active_user)
            db.refresh(other_user)
            lifecycle_views_service.get_active_user_id = lambda _db: int(active_user.id)

            now = utc_now_naive()
            waiting_job = _insert_job(db, source="ba", title="Lifecycle Waiting Mixed")
            processed_job = _insert_job(db, source="ba", title="Lifecycle Processed Mixed")
            foreign_job = _insert_job(db, source="ba", title="Lifecycle Foreign Only")

            db.add(
                Application(
                    job_id=waiting_job.id,
                    user_id=None,
                    bewerbungsdatum=now - timedelta(days=3),
                    unternehmen_name=waiting_job.company_name,
                    unternehmen_city=waiting_job.company_city,
                    stellenbeschreibung_title=waiting_job.title,
                    art_der_bewerbung=4,
                    quelle=waiting_job.source,
                    link=waiting_job.url,
                    ergebnis="",
                )
            )
            db.add(
                Application(
                    job_id=waiting_job.id,
                    user_id=int(active_user.id),
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name="Active Waiting Company",
                    unternehmen_city=waiting_job.company_city,
                    stellenbeschreibung_title=waiting_job.title,
                    art_der_bewerbung=4,
                    quelle=waiting_job.source,
                    link=waiting_job.url,
                    ergebnis="reply",
                )
            )
            db.add(
                Application(
                    job_id=processed_job.id,
                    user_id=None,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name=processed_job.company_name,
                    unternehmen_city=processed_job.company_city,
                    stellenbeschreibung_title=processed_job.title,
                    art_der_bewerbung=4,
                    quelle=processed_job.source,
                    link=processed_job.url,
                    ergebnis="offer",
                )
            )
            db.add(
                Application(
                    job_id=processed_job.id,
                    user_id=int(active_user.id),
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name="Active Processed Company",
                    unternehmen_city=processed_job.company_city,
                    stellenbeschreibung_title=processed_job.title,
                    art_der_bewerbung=4,
                    quelle=processed_job.source,
                    link=processed_job.url,
                    ergebnis="rejected",
                )
            )
            db.add(
                Application(
                    job_id=foreign_job.id,
                    user_id=int(other_user.id),
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name=foreign_job.company_name,
                    unternehmen_city=foreign_job.company_city,
                    stellenbeschreibung_title=foreign_job.title,
                    art_der_bewerbung=4,
                    quelle=foreign_job.source,
                    link=foreign_job.url,
                    ergebnis="reply",
                )
            )
            db.commit()

            waiting_items = list_waiting_items(db)
            self.assertEqual(1, len(waiting_items))
            self.assertEqual(waiting_job.id, int(waiting_items[0]["job_id"]))
            self.assertEqual("reply", str(waiting_items[0]["status_key"]))
            self.assertEqual("Active Waiting Company", str(waiting_items[0]["company"]))

            processed_items = list_processed_items(
                db,
                allowed_statuses={"offer", "rejected", "no_response", "other"},
            )
            self.assertEqual(1, len(processed_items))
            self.assertEqual(processed_job.id, int(processed_items[0]["job_id"]))
            self.assertEqual("rejected", str(processed_items[0]["status_key"]))
            self.assertEqual("Active Processed Company", str(processed_items[0]["company"]))

            jobcenter_data = load_jobcenter_page_data(db)
            jobcenter_items = list(jobcenter_data.get("items") or [])
            self.assertEqual(2, len(jobcenter_items))
            jobcenter_by_job = {int(item["job_id"]): item for item in jobcenter_items}
            self.assertIn(waiting_job.id, jobcenter_by_job)
            self.assertIn(processed_job.id, jobcenter_by_job)
            self.assertNotIn(foreign_job.id, jobcenter_by_job)
            self.assertEqual("reply", str(jobcenter_by_job[waiting_job.id]["ergebnis"]))
            self.assertEqual("rejected", str(jobcenter_by_job[processed_job.id]["ergebnis"]))
        finally:
            lifecycle_views_service.get_active_user_id = original_lifecycle_active_user_id
            db.close()

    def test_jobcenter_page_data_sorts_by_application_date_ascending(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            oldest_job = _insert_job(db, source="ba", title="Jobcenter Sort Oldest")
            changed_job = _insert_job(db, source="ba", title="Jobcenter Sort Changed")
            newest_job = _insert_job(db, source="ba", title="Jobcenter Sort Newest")
            user_id = _active_user_id(db)
            db.add(
                Application(
                    job_id=newest_job.id,
                    user_id=user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=newest_job.company_name,
                    unternehmen_city=newest_job.company_city,
                    stellenbeschreibung_title=newest_job.title,
                    art_der_bewerbung=4,
                    quelle=newest_job.source,
                    link=newest_job.url,
                    ergebnis="",
                )
            )
            db.add(
                Application(
                    job_id=oldest_job.id,
                    user_id=user_id,
                    bewerbungsdatum=now - timedelta(days=4),
                    unternehmen_name=oldest_job.company_name,
                    unternehmen_city=oldest_job.company_city,
                    stellenbeschreibung_title=oldest_job.title,
                    art_der_bewerbung=4,
                    quelle=oldest_job.source,
                    link=oldest_job.url,
                    ergebnis="",
                )
            )
            db.add(
                Application(
                    job_id=changed_job.id,
                    user_id=user_id,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name=changed_job.company_name,
                    unternehmen_city=changed_job.company_city,
                    stellenbeschreibung_title=changed_job.title,
                    art_der_bewerbung=4,
                    quelle=changed_job.source,
                    link=changed_job.url,
                    ergebnis="reply",
                    jobcenter_last_reported_at=now - timedelta(days=1),
                    jobcenter_last_reported_ergebnis="",
                )
            )
            db.commit()

            items = list(load_jobcenter_page_data(db).get("items") or [])

            self.assertEqual(
                [
                    "Jobcenter Sort Oldest",
                    "Jobcenter Sort Changed",
                    "Jobcenter Sort Newest",
                ],
                [str(item["stellenbeschreibung_title"]) for item in items],
            )
            self.assertTrue(items[1]["is_changed"])
        finally:
            db.close()

    def test_application_context_uses_active_rows_and_ignores_legacy_null(self):
        db = self.Session()
        original_context_active_user_id = application_context_service.get_active_user_id
        try:
            active_user = User(name="Context Active User", jobcenter_aktenzeichen="2300", is_active=1)
            other_user = User(name="Context Other User", jobcenter_aktenzeichen="2301", is_active=0)
            db.add(active_user)
            db.add(other_user)
            db.commit()
            db.refresh(active_user)
            db.refresh(other_user)
            application_context_service.get_active_user_id = lambda _db: int(active_user.id)

            now = utc_now_naive()
            mixed_job = _insert_job(db, source="ba", title="Context Mixed Job")
            legacy_only_job = _insert_job(db, source="ba", title="Context Legacy Job")
            foreign_only_job = _insert_job(db, source="ba", title="Context Foreign Job")
            db.add(
                Application(
                    job_id=mixed_job.id,
                    user_id=None,
                    bewerbungsdatum=now - timedelta(days=4),
                    unternehmen_name="Legacy Mixed Company",
                    unternehmen_city=mixed_job.company_city,
                    stellenbeschreibung_title=mixed_job.title,
                    art_der_bewerbung=4,
                    quelle=mixed_job.source,
                    link=mixed_job.url,
                    ergebnis="offer",
                )
            )
            db.add(
                Application(
                    job_id=mixed_job.id,
                    user_id=int(active_user.id),
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name="Active Mixed Company",
                    unternehmen_city=mixed_job.company_city,
                    stellenbeschreibung_title=mixed_job.title,
                    art_der_bewerbung=4,
                    quelle=mixed_job.source,
                    link=mixed_job.url,
                    ergebnis="reply",
                )
            )
            db.add(
                Application(
                    job_id=legacy_only_job.id,
                    user_id=None,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name="Legacy Only Company",
                    unternehmen_city=legacy_only_job.company_city,
                    stellenbeschreibung_title=legacy_only_job.title,
                    art_der_bewerbung=4,
                    quelle=legacy_only_job.source,
                    link=legacy_only_job.url,
                    ergebnis="interview",
                )
            )
            db.add(
                Application(
                    job_id=foreign_only_job.id,
                    user_id=int(other_user.id),
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name="Foreign Only Company",
                    unternehmen_city=foreign_only_job.company_city,
                    stellenbeschreibung_title=foreign_only_job.title,
                    art_der_bewerbung=4,
                    quelle=foreign_only_job.source,
                    link=foreign_only_job.url,
                    ergebnis="offer",
                )
            )
            db.commit()

            candidates = get_report_candidates(db)
            self.assertEqual(1, len(candidates))
            by_job = {int(row.job_id): row for row in candidates}
            self.assertIn(mixed_job.id, by_job)
            self.assertNotIn(legacy_only_job.id, by_job)
            self.assertNotIn(foreign_only_job.id, by_job)
            self.assertEqual(int(active_user.id), int(getattr(by_job[mixed_job.id], "user_id", 0) or 0))
            self.assertEqual("reply", str(getattr(by_job[mixed_job.id], "ergebnis", "") or ""))

            apps, _now, _deleted_ids, jobs_by_id = load_applications_jobs_context(db)
            self.assertEqual(1, len(apps))
            apps_by_job = {int(row.job_id): row for row in apps}
            self.assertIn(mixed_job.id, apps_by_job)
            self.assertNotIn(legacy_only_job.id, apps_by_job)
            self.assertNotIn(foreign_only_job.id, apps_by_job)
            self.assertEqual("Active Mixed Company", str(getattr(apps_by_job[mixed_job.id], "unternehmen_name", "") or ""))
            self.assertIn(mixed_job.id, jobs_by_id)
            self.assertNotIn(legacy_only_job.id, jobs_by_id)
            self.assertNotIn(foreign_only_job.id, jobs_by_id)
        finally:
            application_context_service.get_active_user_id = original_context_active_user_id
            db.close()

    def test_jobs_feed_uses_active_pipeline_skipped_reason_and_ignores_legacy_null(self):
        db = self.Session()
        original_active_user_id = jobs_discovery_feed_service.get_active_user_id
        try:
            active_user = User(name="Feed Active User", jobcenter_aktenzeichen="2500", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            active_user_id = int(active_user.id)
            jobs_discovery_feed_service.get_active_user_id = lambda _db: active_user_id

            job = _insert_job(db, source="ba", title="Feed Pipeline Reason Mixed")
            legacy_only_job = _insert_job(db, source="ba", title="Feed Pipeline Legacy Only")
            if (
                db.query(UserJob.id)
                .filter(UserJob.user_id == active_user_id, UserJob.job_id == int(job.id))
                .first()
                is None
            ):
                db.add(UserJob(user_id=active_user_id, job_id=int(job.id)))
                db.commit()
            if (
                db.query(UserJob.id)
                .filter(UserJob.user_id == active_user_id, UserJob.job_id == int(legacy_only_job.id))
                .first()
                is None
            ):
                db.add(UserJob(user_id=active_user_id, job_id=int(legacy_only_job.id)))
                db.commit()

            now = utc_now_naive()
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=None,
                    action_type="pipeline_skipped",
                    action_at=now,
                    payload_json=json.dumps({"reason": "legacy reason"}, ensure_ascii=False),
                )
            )
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    action_type="pipeline_skipped",
                    action_at=now - timedelta(minutes=1),
                    payload_json=json.dumps({"reason": "active reason"}, ensure_ascii=False),
                )
            )
            db.add(
                JobAction(
                    job_id=legacy_only_job.id,
                    user_id=None,
                    action_type="pipeline_skipped",
                    action_at=now,
                    payload_json=json.dumps({"reason": "legacy only reason"}, ensure_ascii=False),
                )
            )
            db.commit()

            q = build_jobs_base_query(
                db,
                user_id=active_user_id,
                search_text="",
                show_excluded=False,
                source_filters=[],
                source_filters_all=True,
                show_hidden=False,
                show_inactive=True,
                show_online=True,
                inactive_cutoff=now - timedelta(days=30),
            )
            payload = build_jobs_feed_page(
                db,
                q=q,
                inactive_cutoff=now - timedelta(days=30),
                page=1,
                page_size=20,
                sort_by="score",
            )
            items = list(payload.get("items") or [])
            by_id = {int(item["id"]): item for item in items}
            self.assertIn(job.id, by_id)
            self.assertIn(legacy_only_job.id, by_id)
            self.assertEqual(True, bool(by_id[job.id]["pipeline_skipped"]))
            self.assertEqual("active reason", str(by_id[job.id]["pipeline_skipped_reason"]))
            self.assertEqual(False, bool(by_id[legacy_only_job.id]["pipeline_skipped"]))
            self.assertEqual("", str(by_id[legacy_only_job.id]["pipeline_skipped_reason"]))
        finally:
            jobs_discovery_feed_service.get_active_user_id = original_active_user_id
            db.close()

    def test_jobs_base_query_ignores_unscoped_legacy_actions_and_pipeline(self):
        db = self.Session()
        try:
            active_user = User(name="Workspace Active User", jobcenter_aktenzeichen="2501", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            active_user_id = int(active_user.id)

            jobs = [
                _insert_job(db, source="ba", title="Workspace Legacy Applied"),
                _insert_job(db, source="ba", title="Workspace Legacy Deleted"),
                _insert_job(db, source="ba", title="Workspace Legacy Hidden"),
                _insert_job(db, source="ba", title="Workspace Legacy Pipeline"),
            ]
            for job in jobs:
                if (
                    db.query(UserJob.id)
                    .filter(UserJob.user_id == active_user_id, UserJob.job_id == int(job.id))
                    .first()
                    is None
                ):
                    db.add(UserJob(user_id=active_user_id, job_id=int(job.id)))
            db.add(JobAction(job_id=jobs[0].id, user_id=None, action_type="applied"))
            db.add(JobAction(job_id=jobs[1].id, user_id=None, action_type="deleted"))
            db.add(JobAction(job_id=jobs[2].id, user_id=None, action_type="hidden"))
            db.add(
                ApplicationPipeline(
                    job_id=jobs[3].id,
                    user_id=None,
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="legacy",
                )
            )
            db.commit()

            q = build_jobs_base_query(
                db,
                user_id=active_user_id,
                search_text="Workspace Legacy",
                show_excluded=False,
                source_filters=[],
                source_filters_all=True,
                show_hidden=False,
                show_inactive=True,
                show_online=True,
                inactive_cutoff=utc_now_naive() - timedelta(days=30),
            )
            titles = {row.title for row in q.all()}

            self.assertEqual(
                {
                    "Workspace Legacy Applied",
                    "Workspace Legacy Deleted",
                    "Workspace Legacy Hidden",
                    "Workspace Legacy Pipeline",
                },
                titles,
            )
        finally:
            db.close()

    def test_job_detail_payload_prefers_active_pipeline_and_draft_over_legacy(self):
        db = self.Session()
        original_active_user_id = job_detail_view_service.get_active_user_id
        try:
            active_user = User(name="Detail Active User", jobcenter_aktenzeichen="2600", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            job_detail_view_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(db, source="ba", title="Detail Mixed Priority")
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=None,
                    status=PIPELINE_STATUS_NEW,
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="active",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=None,
                    resume_text="Legacy Resume",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    resume_text="Active Resume",
                )
            )
            db.commit()

            payload, _related = build_job_detail_payload(db, job, tags=[], applied=False)
            self.assertEqual(PIPELINE_STATUS_REVIEWED, str(payload.get("pipeline_status") or ""))
            self.assertEqual(True, bool(payload.get("pipeline_has_draft")))
        finally:
            job_detail_view_service.get_active_user_id = original_active_user_id
            db.close()

    def test_job_detail_payload_ignores_unscoped_legacy_pipeline_and_draft(self):
        db = self.Session()
        original_active_user_id = job_detail_view_service.get_active_user_id
        try:
            active_user = User(name="Detail Active User", jobcenter_aktenzeichen="2601", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            job_detail_view_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(db, source="ba", title="Detail Legacy Ignored")
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=None,
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=None,
                    resume_text="Legacy Resume",
                )
            )
            db.commit()

            payload, _related = build_job_detail_payload(db, job, tags=[], applied=False)
            self.assertEqual("", str(payload.get("pipeline_status") or ""))
            self.assertEqual(False, bool(payload.get("pipeline_has_draft")))
            self.assertIsNone(payload.get("pipeline_item_id"))
        finally:
            job_detail_view_service.get_active_user_id = original_active_user_id
            db.close()

    def test_job_detail_payload_ignores_active_pipeline_without_user_job_assignment(self):
        db = self.Session()
        original_active_user_id = job_detail_view_service.get_active_user_id
        try:
            active_user = User(name="Detail Orphan Active", jobcenter_aktenzeichen="2605", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            active_user_id = int(active_user.id)
            job_detail_view_service.get_active_user_id = lambda _db: active_user_id

            job = _insert_job(db, source="ba", title="Detail Orphan Pipeline")
            db.query(UserJob).filter(UserJob.job_id == int(job.id)).delete()
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=active_user_id,
                    status=PIPELINE_STATUS_REVIEWED,
                    created_by="orphan",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=active_user_id,
                    resume_text="Orphan draft",
                )
            )
            db.commit()

            payload, _related = build_job_detail_payload(db, job, tags=[], applied=False)
            self.assertEqual("", str(payload.get("pipeline_status") or ""))
            self.assertEqual(False, bool(payload.get("pipeline_has_draft")))
            self.assertIsNone(payload.get("pipeline_item_id"))
        finally:
            job_detail_view_service.get_active_user_id = original_active_user_id
            db.close()

    def test_manual_description_action_ignores_unscoped_legacy_pipeline(self):
        db = self.Session()
        original_active_user_id = jobs_actions_service.get_active_user_id
        try:
            active_user = User(name="Action Active User", jobcenter_aktenzeichen="2602", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            jobs_actions_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(db, source="indeed_email", title="Manual Legacy Pipeline Ignored")
            legacy_item = ApplicationPipeline(
                job_id=job.id,
                user_id=None,
                status=PIPELINE_STATUS_NEW,
                created_by="legacy",
            )
            db.add(legacy_item)
            db.commit()

            exists, changed, error = jobs_actions_service.save_job_manual_description_action(
                db,
                job_id=job.id,
                manual_full_text="Detailed manual vacancy description with enough useful text.",
            )
            db.commit()

            self.assertTrue(exists)
            self.assertTrue(changed)
            self.assertIsNone(error)
            db.refresh(legacy_item)
            self.assertEqual(PIPELINE_STATUS_NEW, legacy_item.status)
        finally:
            jobs_actions_service.get_active_user_id = original_active_user_id
            db.close()

    def test_job_detail_mutations_reject_jobs_not_assigned_to_active_user(self):
        db = self.Session()
        token = None
        try:
            owner_user = User(name="Owner User", jobcenter_aktenzeichen="2603", is_active=1)
            active_user = User(name="Different Active User", jobcenter_aktenzeichen="2604", is_active=0)
            db.add_all([owner_user, active_user])
            db.commit()
            db.refresh(owner_user)
            db.refresh(active_user)

            job = _insert_job(db, source="indeed_email", title="Unassigned Detail Mutation")
            job.vacancy_full_text = None
            db.commit()
            job_id = int(job.id)

            token = set_current_ingest_user_id(int(active_user.id))
            exists, changed, error = jobs_actions_service.save_job_manual_description_action(
                db,
                job_id=job_id,
                manual_full_text="A manual description that should not be saved.",
            )
            self.assertFalse(exists)
            self.assertFalse(changed)
            self.assertIsNone(error)
            self.assertFalse(jobs_actions_service.enrich_job_detail_action(db, job_id=job_id))
            self.assertFalse(jobs_actions_service.mark_job_unavailable_action(db, job_id=job_id))

            fresh = db.query(Job).filter(Job.id == job_id).first()
            self.assertIsNotNone(fresh)
            self.assertEqual("", str(fresh.vacancy_full_text or ""))
            self.assertNotEqual("unavailable", str(fresh.availability_status or ""))
        finally:
            if token is not None:
                reset_current_ingest_user_id(token)
            db.close()

    def test_filter_pipeline_items_by_status_and_source(self):
        db = self.Session()
        try:
            job_a = _insert_job(db, source="ba", title="Python Engineer")
            job_b = _insert_job(db, source="jooble", title="Data Engineer")
            item_a, _ = add_job_to_pipeline(db, job_a.id, created_by="test")
            item_b, _ = add_job_to_pipeline(db, job_b.id, created_by="test")
            item_b.status = PIPELINE_STATUS_FAILED
            item_b.status_reason = "missing visa"
            db.commit()

            by_status = list_pipeline_items(db, status=PIPELINE_STATUS_FAILED)
            self.assertEqual(len(by_status), 1)
            self.assertEqual(by_status[0]["job"]["id"], job_b.id)

            by_source = list_pipeline_items(db, source="ba")
            self.assertEqual(len(by_source), 1)
            self.assertEqual(by_source[0]["job"]["id"], job_a.id)
        finally:
            db.close()

    def test_return_to_draft_ready_for_job_allows_only_reviewed(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Return To Draft Service")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = "reviewed"
            db.commit()

            row, changed, error = return_pipeline_to_draft_ready_for_job(
                db,
                job_id=job.id,
            )
            self.assertIsNotNone(row)
            self.assertTrue(changed)
            self.assertEqual(error, "")
            self.assertEqual(row.status, PIPELINE_STATUS_DRAFT_READY)

            row_second, changed_second, error_second = return_pipeline_to_draft_ready_for_job(
                db,
                job_id=job.id,
            )
            self.assertIsNotNone(row_second)
            self.assertFalse(changed_second)
            self.assertEqual(
                error_second,
                "only reviewed status can be returned to draft_ready",
            )
        finally:
            db.close()

    def test_mark_job_as_applied_respects_pipeline_creation_flag(self):
        db = self.Session()
        try:
            job_no_create = _insert_job(db, source="ba", title="Apply Service No Pipeline")
            ok_no_create = mark_job_as_applied(
                db,
                job_id=job_no_create.id,
                create_pipeline_if_missing=False,
            )
            db.commit()
            self.assertTrue(ok_no_create)
            self.assertIsNone(
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_no_create.id)
                .first()
            )
            self.assertIsNotNone(
                db.query(Application).filter(Application.job_id == job_no_create.id).first()
            )

            job_create = _insert_job(db, source="ba", title="Apply Service Create Pipeline")
            ok_create = mark_job_as_applied(
                db,
                job_id=job_create.id,
                create_pipeline_if_missing=True,
                pipeline_created_by="service_test",
            )
            db.commit()
            self.assertTrue(ok_create)
            created_item = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_create.id)
                .first()
            )
            self.assertIsNotNone(created_item)
            self.assertEqual(created_item.status, PIPELINE_STATUS_APPLIED)
            self.assertEqual(created_item.created_by, "service_test")
        finally:
            db.close()

    def test_mark_job_as_unapplied_rolls_back_and_can_create_pipeline(self):
        db = self.Session()
        try:
            active_user_id = _active_user_id(db)
            job_existing = _insert_job(db, source="ba", title="Unapply Service Existing Pipeline")
            item_existing, _ = add_job_to_pipeline(db, job_existing.id, created_by="test")
            item_existing.status = PIPELINE_STATUS_APPLIED
            db.add(JobAction(job_id=job_existing.id, user_id=active_user_id, action_type="applied"))
            db.add(
                Application(
                    job_id=job_existing.id,
                    user_id=active_user_id,
                    unternehmen_name=job_existing.company_name,
                    unternehmen_city=job_existing.company_city,
                    stellenbeschreibung_title=job_existing.title,
                    art_der_bewerbung=4,
                    quelle=job_existing.source,
                    link=job_existing.url,
                )
            )
            db.commit()

            ok_existing = mark_job_as_unapplied(
                db,
                job_id=job_existing.id,
                create_pipeline_if_missing=True,
                pipeline_created_by="service_unapply",
            )
            db.commit()
            self.assertTrue(ok_existing)
            fresh_existing = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_existing.id)
                .first()
            )
            self.assertIsNotNone(fresh_existing)
            self.assertEqual(fresh_existing.status, PIPELINE_STATUS_NEW)
            self.assertIsNone(
                db.query(Application).filter(Application.job_id == job_existing.id).first()
            )
            self.assertIsNone(
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_existing.id,
                    JobAction.action_type == "applied",
                )
                .first()
            )

            job_missing = _insert_job(db, source="ba", title="Unapply Service Missing Pipeline")
            job_missing.vacancy_full_text = "x" * 400
            db.add(JobAction(job_id=job_missing.id, user_id=active_user_id, action_type="applied"))
            db.add(
                Application(
                    job_id=job_missing.id,
                    user_id=active_user_id,
                    unternehmen_name=job_missing.company_name,
                    unternehmen_city=job_missing.company_city,
                    stellenbeschreibung_title=job_missing.title,
                    art_der_bewerbung=4,
                    quelle=job_missing.source,
                    link=job_missing.url,
                )
            )
            db.commit()

            clear_applied_artifacts(db, job_id=job_missing.id)
            db.commit()
            self.assertIsNone(
                db.query(Application).filter(Application.job_id == job_missing.id).first()
            )
            self.assertIsNone(
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_missing.id,
                    JobAction.action_type == "applied",
                    JobAction.user_id == active_user_id,
                )
                .first()
            )
            db.add(JobAction(job_id=job_missing.id, user_id=active_user_id, action_type="applied"))
            db.add(
                Application(
                    job_id=job_missing.id,
                    user_id=active_user_id,
                    unternehmen_name=job_missing.company_name,
                    unternehmen_city=job_missing.company_city,
                    stellenbeschreibung_title=job_missing.title,
                    art_der_bewerbung=4,
                    quelle=job_missing.source,
                    link=job_missing.url,
                )
            )
            db.commit()

            ok_missing = mark_job_as_unapplied(
                db,
                job_id=job_missing.id,
                create_pipeline_if_missing=True,
                pipeline_created_by="service_unapply",
            )
            db.commit()
            self.assertTrue(ok_missing)
            created_missing = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_missing.id)
                .first()
            )
            self.assertIsNotNone(created_missing)
            self.assertEqual(created_missing.status, PIPELINE_STATUS_ENRICHED)
            self.assertEqual(created_missing.created_by, "service_unapply")
        finally:
            db.close()

    def test_unapply_ignores_unscoped_legacy_artifacts_and_draft(self):
        db = self.Session()
        original_active_user_id = pipeline_service.get_active_user_id
        try:
            active_user = User(name="Unapply Active User", jobcenter_aktenzeichen="2002", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            active_user_id = int(active_user.id)
            pipeline_service.get_active_user_id = lambda _db: active_user_id

            job = _insert_job(db, source="ba", title="Unapply Legacy Artifacts Ignored")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_APPLIED
            db.add(JobAction(job_id=job.id, user_id=None, action_type="applied"))
            db.add(
                Application(
                    job_id=job.id,
                    user_id=None,
                    unternehmen_name="Legacy Company",
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    quelle=job.source,
                    link=job.url,
                )
            )
            db.add(ApplicationDraft(job_id=job.id, user_id=None, resume_text="legacy draft"))
            db.add(JobAction(job_id=job.id, user_id=active_user_id, action_type="applied"))
            db.add(
                Application(
                    job_id=job.id,
                    user_id=active_user_id,
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    quelle=job.source,
                    link=job.url,
                )
            )
            db.commit()

            ok = mark_job_as_unapplied(db, job_id=job.id, create_pipeline_if_missing=True)
            db.commit()

            self.assertTrue(ok)
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.job_id == job.id).first()
            self.assertIsNotNone(row)
            self.assertEqual(PIPELINE_STATUS_NEW, row.status)
            self.assertIsNotNone(
                db.query(Application).filter(Application.job_id == job.id, Application.user_id.is_(None)).first()
            )
            self.assertIsNotNone(
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "applied", JobAction.user_id.is_(None))
                .first()
            )
            self.assertIsNone(
                db.query(Application).filter(Application.job_id == job.id, Application.user_id == active_user_id).first()
            )
            self.assertIsNone(
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "applied", JobAction.user_id == active_user_id)
                .first()
            )
        finally:
            pipeline_service.get_active_user_id = original_active_user_id
            db.close()

    def test_promote_pipeline_item_to_enriched_if_needed(self):
        db = self.Session()
        try:
            job_new = _insert_job(db, source="ba", title="Promote Enriched New")
            item_new, _ = add_job_to_pipeline(db, job_new.id, created_by="test")
            item_new.status_reason = "temp"
            changed_new = promote_pipeline_item_to_enriched_if_needed(item_new)
            self.assertTrue(changed_new)
            self.assertEqual(item_new.status, PIPELINE_STATUS_ENRICHED)
            self.assertIsNone(item_new.status_reason)

            job_reviewed = _insert_job(db, source="ba", title="Promote Enriched Reviewed")
            item_reviewed, _ = add_job_to_pipeline(db, job_reviewed.id, created_by="test")
            item_reviewed.status = "reviewed"
            changed_reviewed = promote_pipeline_item_to_enriched_if_needed(item_reviewed)
            self.assertFalse(changed_reviewed)
            self.assertEqual(item_reviewed.status, "reviewed")

            job_failed = _insert_job(db, source="ba", title="Promote Enriched Failed")
            item_failed, _ = add_job_to_pipeline(db, job_failed.id, created_by="test")
            item_failed.status = "failed"
            changed_failed = promote_pipeline_item_to_enriched_if_needed(item_failed)
            self.assertFalse(changed_failed)
            self.assertEqual(item_failed.status, "failed")
        finally:
            db.close()

    def test_create_manual_job_and_pipeline_item(self):
        db = self.Session()
        try:
            item, job = create_manual_job_and_add_pipeline(
                db,
                company="Manual GmbH",
                title="Manual Backend Role",
                city="Berlin",
                url="https://manual.example.org/job/1",
                created_by="manual_test",
            )
            self.assertEqual(job.source, "user_added")
            self.assertEqual(item.job_id, job.id)
            self.assertEqual(item.status, PIPELINE_STATUS_NEW)
        finally:
            db.close()

    def test_create_manual_job_uses_human_fallback_labels(self):
        db = self.Session()
        try:
            _item, job = create_manual_job_and_add_pipeline(
                db,
                company="",
                title="",
                city="",
                url="",
                created_by="manual_test",
            )
            self.assertEqual("Unbekanntes Unternehmen", job.company_name)
            self.assertEqual("Unbenannte Stelle", job.title)
            self.assertNotIn("Manual", f"{job.company_name} {job.title}")
        finally:
            db.close()

    def test_pipeline_form_collectors_normalize_route_payloads(self):
        self.assertEqual(
            collect_manual_pipeline_job_form(
                {
                    "company": "Manual GmbH",
                    "title": "Backend",
                    "city": "Berlin",
                    "url": "https://example.org/job",
                }
            ),
            {
                "company": "Manual GmbH",
                "title": "Backend",
                "city": "Berlin",
                "url": "https://example.org/job",
            },
        )
        self.assertEqual(collect_pipeline_remove_form({"reason": "not fit"}), {"reason": "not fit"})
        self.assertEqual(
            collect_pipeline_enrich_filters(
                {
                    "status": "applied",
                    "source": " BA ",
                    "date_from": "2026-05-01",
                    "date_to": "2026-05-22",
                }
            ),
            {
                "status": PIPELINE_STATUS_APPLIED,
                "include_applied": True,
                "source": "ba",
                "date_from_raw": "2026-05-01",
                "date_to_raw": "2026-05-22",
            },
        )

    def test_create_manual_job_rejects_unsafe_external_url(self):
        db = self.Session()
        try:
            _item, job = create_manual_job_and_add_pipeline(
                db,
                company="Manual Unsafe GmbH",
                title="Manual Unsafe Link",
                url="javascript:alert(1)",
                created_by="manual_test",
            )
            self.assertIsNone(job.url)
        finally:
            db.close()

    def test_list_pipeline_uses_ba_external_id_as_effective_url(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="BA No URL")
            job.url = None
            job.external_id = "10000-1234567890-S"
            db.commit()
            add_job_to_pipeline(db, job.id, created_by="test")

            rows = list_pipeline_items(db, source="ba")
            self.assertEqual(len(rows), 1)
            self.assertEqual(
                rows[0]["job"]["url"],
                "https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-1234567890-S",
            )
            self.assertTrue(rows[0]["can_enrich"])
        finally:
            db.close()

    def test_list_pipeline_uses_job_source_effective_url(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="BA Via JobSource")
            job.url = None
            job.external_id = None
            db.add(
                JobSource(
                    job_id=job.id,
                    source="ba",
                    external_id="10000-9999999999-S",
                    url=None,
                    first_seen_at=utc_now_naive(),
                    last_seen_at=utc_now_naive(),
                )
            )
            db.commit()
            add_job_to_pipeline(db, job.id, created_by="test")

            rows = list_pipeline_items(db, source="ba")
            self.assertEqual(len(rows), 1)
            self.assertEqual(
                rows[0]["job"]["url"],
                "https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-9999999999-S",
            )
            self.assertTrue(rows[0]["can_enrich"])
        finally:
            db.close()

    def test_list_pipeline_marks_arbeitnow_enrichment_not_required(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="arbeitnow", title="Arbeitnow Full Description")
            add_job_to_pipeline(db, job.id, created_by="test")
            rows = list_pipeline_items(db, source="arbeitnow")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["job"]["source"], "arbeitnow")
            self.assertEqual(rows[0]["enrichment_not_required"], True)
            self.assertTrue(rows[0]["can_enrich"])
        finally:
            db.close()

    def test_list_pipeline_disables_enrich_for_jooble(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="jooble", title="Jooble Enrich Disabled")
            add_job_to_pipeline(db, job.id, created_by="test")
            rows = list_pipeline_items(db, source="jooble")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["job"]["source"], "jooble")
            self.assertTrue(rows[0]["enrich_disabled_source"])
            self.assertFalse(rows[0]["can_enrich"])
        finally:
            db.close()

    def test_list_pipeline_disables_enrich_for_indeed_email(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Enrich Disabled")
            add_job_to_pipeline(db, job.id, created_by="test")
            rows = list_pipeline_items(db, source="indeed_email")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["job"]["source"], "indeed_email")
            self.assertTrue(rows[0]["enrich_disabled_source"])
            self.assertFalse(rows[0]["can_enrich"])
        finally:
            db.close()


class ApplicationPipelineRoutesTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self._gate_files: list[Path] = []
        self.original_pipeline_session_local = pipeline_routes.SessionLocal
        self.original_drafts_session_local = drafts_routes.SessionLocal
        self.original_jobs_session_local = jobs_routes.SessionLocal
        self.original_jobcenter_session_local = jobcenter_routes.SessionLocal
        self.original_reports_session_local = reports_routes.SessionLocal
        pipeline_routes.SessionLocal = self.Session
        drafts_routes.SessionLocal = self.Session
        jobs_routes.SessionLocal = self.Session
        jobcenter_routes.SessionLocal = self.Session
        reports_routes.SessionLocal = self.Session

        docs_dir = settings.data_dir / "profile_docs"
        docs_dir.mkdir(parents=True, exist_ok=True)
        stored_name = f"test_cv_{uuid.uuid4().hex}.pdf"
        file_path = docs_dir / stored_name
        pdf = canvas.Canvas(str(file_path), pagesize=A4)
        pdf.drawString(72, 800, "Gate Test")
        pdf.drawString(72, 780, "gate@example.com")
        pdf.drawString(72, 760, "Backend Engineer with Python, FastAPI, PostgreSQL, Docker and production support experience")
        pdf.drawString(72, 740, "Worked on backend APIs, integrations, databases, deployment pipelines and maintenance tasks")
        pdf.save()
        self._gate_files.append(file_path)

        db = self.Session()
        try:
            active_user = get_active_user(db)
            profile = get_or_create_profile_for_user(db, active_user)
            profile.full_name = "Gate Test"
            profile.email = "gate@example.com"
            db.commit()
            db.refresh(profile)
            self.active_user_id = int(profile.user_id or 0)
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "personal-1",
                            "section": "personal",
                            "title": "Persoenliche Daten",
                            "kind": "personal",
                            "items": [
                                {"key": "name", "label": "Name", "value": "Gate Test"},
                                {"key": "email", "label": "E-Mail-Adresse", "value": "gate@example.com"},
                            ],
                        },
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": ["Backend engineer with Python, APIs, PostgreSQL, Docker and operations focus."],
                        },
                    ],
                },
                db=db,
            )
            db.add(
                CandidateDocument(
                    profile_id=profile.id,
                    doc_type="cv",
                    original_name="cv.pdf",
                    stored_name=stored_name,
                    mime_type="application/pdf",
                    size_bytes=int(file_path.stat().st_size),
                )
            )
            db.commit()
        finally:
            db.close()

    def tearDown(self):
        pipeline_routes.SessionLocal = self.original_pipeline_session_local
        drafts_routes.SessionLocal = self.original_drafts_session_local
        jobs_routes.SessionLocal = self.original_jobs_session_local
        jobcenter_routes.SessionLocal = self.original_jobcenter_session_local
        reports_routes.SessionLocal = self.original_reports_session_local
        for file_path in self._gate_files:
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                pass
        self.engine.dispose()

    def test_pipeline_page_renders(self):
        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)

    def test_pipeline_page_hides_applied_items_by_default_but_allows_status_filter(self):
        db = self.Session()
        try:
            job_active = _insert_job(db, source="ba", title="Pipeline Active Visible")
            item_active, _ = add_job_to_pipeline(db, job_active.id, created_by="test")
            job_applied = _insert_job(db, source="ba", title="Pipeline Applied Hidden")
            item_applied, _ = add_job_to_pipeline(db, job_applied.id, created_by="test")
            item_active.status = "reviewed"
            item_applied.status = PIPELINE_STATUS_APPLIED
            db.commit()
            applied_job_id = job_applied.id
        finally:
            db.close()

        resp_default = self.client.get("/applications/pipeline")
        self.assertEqual(resp_default.status_code, 200)
        html_default = resp_default.get_data(as_text=True)
        self.assertIn("Pipeline Active Visible", html_default)
        self.assertNotIn("Pipeline Applied Hidden", html_default)
        self.assertNotIn(f"/jobs/{applied_job_id}", html_default)

        resp_applied = self.client.get("/applications/pipeline?status=applied")
        self.assertEqual(resp_applied.status_code, 200)
        html_applied = resp_applied.get_data(as_text=True)
        self.assertIn("Pipeline Applied Hidden", html_applied)

    def test_pipeline_page_contains_inline_manual_add_controls(self):
        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('id="toggleManualRow"', html)
        self.assertIn('id="manual-inline-form"', html)
        self.assertIn('id="manual-row-form"', html)

    def test_pipeline_vacancy_title_opens_in_new_tab(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Open In New Tab Job")
            add_job_to_pipeline(db, job.id, created_by="test")
        finally:
            db.close()

        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('target="_blank"', html)
        self.assertIn("Open In New Tab Job", html)

    def test_pipeline_source_link_omits_unsafe_external_url(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="custom", title="Unsafe Pipeline Link Job")
            job.url = "javascript:alert(1)"
            db.add(
                JobSource(
                    job_id=job.id,
                    source="custom",
                    external_id="unsafe",
                    url="http://127.0.0.1:5000/private",
                )
            )
            add_job_to_pipeline(db, job.id, created_by="test")
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Unsafe Pipeline Link Job", html)
        self.assertNotIn("javascript:alert", html)
        self.assertNotIn("127.0.0.1:5000", html)
        self.assertNotIn('class="job-source-link"', html)

    def test_pipeline_title_opens_draft_by_default_when_draft_exists_before_review(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Draft First Link Job")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_DRAFT_READY
            db.add(ApplicationDraft(job_id=job.id, user_id=self.active_user_id, resume_text="ready draft"))
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertRegex(
            html,
            rf'href="/applications/drafts/{job_id}\?back=[^"]+"[^>]*>Draft First Link Job</a>',
        )

    def test_pipeline_title_opens_vacancy_when_reviewed_even_if_draft_exists(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Reviewed Opens Vacancy Job")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_REVIEWED
            db.add(ApplicationDraft(job_id=job.id, user_id=self.active_user_id, resume_text="ready draft"))
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertRegex(
            html,
            rf'href="/jobs/{job_id}\?back=[^"]+"[^>]*>Reviewed Opens Vacancy Job</a>',
        )

    def test_pipeline_page_has_pagination_like_jobs(self):
        db = self.Session()
        try:
            for idx in range(25):
                job = _insert_job(db, source="ba", title=f"Paginated Job {idx}")
                add_job_to_pipeline(db, job.id, created_by="test")
        finally:
            db.close()

        resp_page_1 = self.client.get("/applications/pipeline?page=1")
        self.assertEqual(resp_page_1.status_code, 200)
        html_page_1 = resp_page_1.get_data(as_text=True)
        self.assertEqual(html_page_1.count('Paginated Job '), 20)
        self.assertIn("page=2", html_page_1)

        resp_page_2 = self.client.get("/applications/pipeline?page=2")
        self.assertEqual(resp_page_2.status_code, 200)
        html_page_2 = resp_page_2.get_data(as_text=True)
        self.assertEqual(html_page_2.count('Paginated Job '), 5)

    def test_pipeline_page_shows_not_required_hint_for_arbeitnow(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="arbeitnow", title="Hint Arbeitnow")
            add_job_to_pipeline(db, job.id, created_by="test")
        finally:
            db.close()
        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Обогащение не требуется", html)

    def test_add_job_via_route(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Backend")
            job_id = job.id
        finally:
            db.close()

        add_resp = self.client.post(
            f"/applications/pipeline/add/{job_id}",
            data={"next": "/applications/pipeline"},
        )
        self.assertEqual(add_resp.status_code, 302)

        db = self.Session()
        try:
            row = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id)
                .first()
            )
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "new")
            self.assertFalse((row.status_reason or "").strip())
        finally:
            db.close()

    def test_jobs_apply_syncs_pipeline_and_jobcenter(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Applied")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/apply",
            data={"next": "/jobs", "override_reason": "test direct apply"},
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "applied")
            app_row = db.query(Application).filter(Application.job_id == row.job_id).first()
            self.assertIsNotNone(app_row)
            action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == row.job_id,
                    JobAction.action_type == "applied",
                )
                .first()
            )
            self.assertIsNotNone(action)
        finally:
            db.close()

    def test_jobs_apply_without_next_redirects_to_waiting(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Applied Waiting Redirect")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_APPLY_IN_PROGRESS
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(f"/jobs/{job_id}/apply", data={})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith("/jobs/waiting"))

    def test_jobcenter_get_does_not_auto_create_missing_application_rows(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Jobcenter No Auto Sync")
            db.add(JobAction(job_id=job.id, user_id=self.active_user_id, action_type="applied"))
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get("/jobcenter")
        self.assertEqual(resp.status_code, 200)

        db = self.Session()
        try:
            app_row = db.query(Application).filter(Application.job_id == job_id).first()
            self.assertIsNone(app_row)
        finally:
            db.close()

    def test_jobcenter_uses_job_detail_contact_when_application_is_created(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Jobcenter Contact From Detail")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        contact_resp = self.client.post(
            f"/jobs/{job_id}/contact",
            data={
                "contact_name": "Maria Schmidt",
                "contact_email": "Maria.Schmidt@Example.ORG",
                "contact_phone": "+49 30 123",
                "next": f"/jobs/{job_id}",
            },
        )
        self.assertEqual(contact_resp.status_code, 302)

        apply_resp = self.client.post(
            f"/jobs/{job_id}/apply-manual",
            data={"next": f"/jobs/{job_id}", "override_reason": "test contact sync"},
        )
        self.assertEqual(apply_resp.status_code, 302)

        resp = self.client.get("/jobcenter")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('value="Maria Schmidt"', html)
        self.assertIn('value="maria.schmidt@example.org / +49 30 123"', html)

    def test_job_detail_contact_save_fills_empty_existing_jobcenter_contact(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Existing Jobcenter Contact From Detail")
            add_job_to_pipeline(db, job.id, created_by="test")
            app_row = Application(
                job_id=job.id,
                user_id=self.active_user_id,
                bewerbungsdatum=utc_now_naive(),
                unternehmen_name=job.company_name,
                stellenbeschreibung_title=job.title,
                art_der_bewerbung=4,
                quelle=job.source,
            )
            db.add(app_row)
            db.commit()
            job_id = job.id
        finally:
            db.close()

        contact_resp = self.client.post(
            f"/jobs/{job_id}/contact",
            data={
                "contact_name": "Alex Contact",
                "contact_email": "alex@example.org",
                "contact_phone": "",
                "next": f"/jobs/{job_id}",
            },
        )
        self.assertEqual(contact_resp.status_code, 302)

        resp = self.client.get("/jobcenter")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('value="Alex Contact"', html)
        self.assertIn('value="alex@example.org"', html)

    def test_jobcenter_reads_job_detail_contact_fallback_for_existing_blank_row(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Existing Blank Jobcenter Contact")
            add_job_to_pipeline(db, job.id, created_by="test")
            db.add(
                JobContact(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    name="Fallback Contact",
                    email="fallback@example.org",
                    phone="+49 89",
                )
            )
            db.add(
                Application(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=utc_now_naive(),
                    unternehmen_name=job.company_name,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    quelle=job.source,
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobcenter")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('value="Fallback Contact"', html)
        self.assertIn('value="fallback@example.org / +49 89"', html)

    def test_jobcenter_report_create_auto_syncs_missing_applied_rows(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Jobcenter Auto Sync Report")
            db.add(JobAction(job_id=job.id, user_id=self.active_user_id, action_type="applied"))
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            app_row = db.query(Application).filter(Application.job_id == job_id).first()
            self.assertIsNotNone(app_row)
            report = db.query(JobcenterReport).order_by(JobcenterReport.id.desc()).first()
            self.assertIsNotNone(report)
            report_id = report.id
        finally:
            db.close()

        pdf_resp = self.client.get(f"/jobcenter/reports/{report_id}/pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp.mimetype, "application/pdf")
        self.assertTrue(pdf_resp.get_data().startswith(b"%PDF"))

    def test_jobcenter_report_create_ignores_external_referrer_when_queue_empty(self):
        resp = self.client.post(
            "/jobcenter/reports/create",
            data={},
            headers={"Referer": "https://evil.example/phish"},
        )
        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get("Location") or ""
        self.assertTrue(location.startswith("/reports/history"))
        self.assertIn("?notice=", location)

    def test_jobcenter_report_create_blocks_second_draft(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Jobcenter First Draft")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    ergebnis=None,
                    quelle="test",
                    link=job.url,
                )
            )
            db.commit()
        finally:
            db.close()

        first = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(first.status_code, 302)

        second = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(second.status_code, 302)
        location = second.headers.get("Location") or ""
        self.assertIn("/reports/history/", location)
        self.assertIn("?notice=", location)

        db = self.Session()
        try:
            self.assertEqual(db.query(JobcenterReport).count(), 1)
        finally:
            db.close()

    def test_jobs_reactivate_ignores_external_referrer(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Reactivate Redirect Safety")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/reactivate",
            headers={"Referer": "https://evil.example/phish"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/jobs")

    def test_jobcenter_report_detail_uses_snapshot_rows(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Snapshot Vacancy")
            app_row = Application(
                job_id=job.id,
                user_id=self.active_user_id,
                bewerbungsdatum=now - timedelta(days=5),
                unternehmen_name="Snapshot Company",
                unternehmen_city="Berlin",
                stellenbeschreibung_title="Snapshot Vacancy",
                art_der_bewerbung=3,
                ergebnis="reply",
                quelle="test",
                link=job.url,
                ansprechpartner_name="Original Contact",
                ansprechpartner_kontakt="original@example.org",
                jobcenter_last_reported_at=now - timedelta(days=10),
                jobcenter_last_reported_ergebnis="",
            )
            db.add(app_row)
            db.commit()
            app_id = app_row.id
        finally:
            db.close()

        create_resp = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(create_resp.status_code, 302)

        db = self.Session()
        try:
            report = db.query(JobcenterReport).order_by(JobcenterReport.id.desc()).first()
            self.assertIsNotNone(report)
            report_id = report.id
            app_row = db.query(Application).filter(Application.id == app_id).first()
            assert app_row is not None
            app_row.unternehmen_name = "Updated Company"
            app_row.stellenbeschreibung_title = "Updated Vacancy"
            app_row.ansprechpartner_name = "Updated Contact"
            db.commit()
        finally:
            db.close()

        detail_resp = self.client.get(f"/jobcenter/reports/{report_id}")
        self.assertEqual(detail_resp.status_code, 200)
        html = detail_resp.get_data(as_text=True)
        self.assertIn("Snapshot Company", html)
        self.assertIn("Snapshot Vacancy", html)
        self.assertIn("Original Contact", html)
        self.assertIn("Изменения: 1", html)
        self.assertIn("Состав", self.client.get("/jobcenter/reports").get_data(as_text=True))

    def test_jobcenter_report_pdf_uses_human_filename_with_sent_date(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            db.query(User).update(
                {
                    User.name: "Candidate User",
                    User.jobcenter_aktenzeichen: "DEMO-CASE-001",
                },
                synchronize_session=False,
            )
            db.query(CandidateProfile).update(
                {
                    CandidateProfile.full_name: "Candidate User",
                    CandidateProfile.jobcenter_aktenzeichen: "DEMO-CASE-001",
                },
                synchronize_session=False,
            )
            active_user = db.query(User).order_by(User.id.asc()).first()
            has_profile = (
                db.query(CandidateProfile.id)
                .filter(CandidateProfile.user_id == (active_user.id if active_user else -1))
                .first()
                is not None
            )
            if active_user is not None and not has_profile:
                db.add(
                    CandidateProfile(
                        user_id=active_user.id,
                        full_name="Candidate User",
                        jobcenter_aktenzeichen="DEMO-CASE-001",
                    )
                )
            job = _insert_job(db, source="ba", title="Filename Vacancy")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    ergebnis=None,
                    quelle="test",
                    link=job.url,
                )
            )
            db.commit()
        finally:
            db.close()

        create_resp = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(create_resp.status_code, 302)

        db = self.Session()
        try:
            report = db.query(JobcenterReport).order_by(JobcenterReport.id.desc()).first()
            self.assertIsNotNone(report)
            report_id = report.id
            report.created_at = now.replace(year=2026, month=3, day=20, hour=9, minute=0, second=0, microsecond=0)
            report.sent_at = now.replace(year=2026, month=3, day=29, hour=17, minute=16, second=0, microsecond=0)
            report.status = "sent"
            db.commit()
        finally:
            db.close()

        pdf_resp = self.client.get(f"/jobcenter/reports/{report_id}/pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        content_disposition = pdf_resp.headers.get("Content-Disposition") or ""
        self.assertIn(
            f'filename="Bewerbungstagebuch_User_{report_id}_29.03.2026.pdf"',
            content_disposition,
        )

    def test_jobcenter_report_pdf_uses_profile_metadata_for_pdf_header(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            db.query(User).update(
                {
                    User.name: "Candidate User",
                    User.jobcenter_aktenzeichen: "DEMO-CASE-001",
                },
                synchronize_session=False,
            )
            db.query(CandidateProfile).update(
                {
                    CandidateProfile.full_name: "Candidate User",
                    CandidateProfile.jobcenter_aktenzeichen: "DEMO-CASE-001",
                },
                synchronize_session=False,
            )
            active_user = db.query(User).order_by(User.id.asc()).first()
            has_profile = (
                db.query(CandidateProfile.id)
                .filter(CandidateProfile.user_id == (active_user.id if active_user else -1))
                .first()
                is not None
            )
            if active_user is not None and not has_profile:
                db.add(
                    CandidateProfile(
                        user_id=active_user.id,
                        full_name="Candidate User",
                        jobcenter_aktenzeichen="DEMO-CASE-001",
                    )
                )
            job = _insert_job(db, source="ba", title="Header Vacancy")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=4,
                    ergebnis=None,
                    quelle="test",
                    link=job.url,
                )
            )
            db.commit()
        finally:
            db.close()

        create_resp = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(create_resp.status_code, 302)

        db = self.Session()
        try:
            report = db.query(JobcenterReport).order_by(JobcenterReport.id.desc()).first()
            self.assertIsNotNone(report)
            report_id = report.id
        finally:
            db.close()

        captured: dict[str, object] = {}
        original_builder = reports_routes.build_jobcenter_pdf
        try:
            def _fake_build_jobcenter_pdf(rows, *, person_name="Bewerber", jobcenter_aktenzeichen=""):
                captured["rows"] = rows
                captured["person_name"] = person_name
                captured["jobcenter_aktenzeichen"] = jobcenter_aktenzeichen
                return b"%PDF-1.4\nfake"

            reports_routes.build_jobcenter_pdf = _fake_build_jobcenter_pdf
            pdf_resp = self.client.get(f"/jobcenter/reports/{report_id}/pdf")
        finally:
            reports_routes.build_jobcenter_pdf = original_builder

        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(captured.get("person_name"), "Candidate User")
        self.assertEqual(captured.get("jobcenter_aktenzeichen"), "DEMO-CASE-001")

    def test_jobcenter_shows_only_new_and_changed_report_queue_rows(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            job_new = _insert_job(db, source="ba", title="Jobcenter New Queue Row")
            job_changed = _insert_job(db, source="ba", title="Jobcenter Changed Queue Row")
            job_hidden = _insert_job(db, source="ba", title="Jobcenter Hidden Queue Row")

            db.add(
                Application(
                    job_id=job_new.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=3),
                    unternehmen_name=job_new.company_name,
                    unternehmen_city=job_new.company_city,
                    stellenbeschreibung_title=job_new.title,
                    art_der_bewerbung=4,
                    ergebnis=None,
                    quelle="test",
                    link=job_new.url,
                )
            )
            db.add(
                Application(
                    job_id=job_changed.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=6),
                    unternehmen_name=job_changed.company_name,
                    unternehmen_city=job_changed.company_city,
                    stellenbeschreibung_title=job_changed.title,
                    art_der_bewerbung=4,
                    ergebnis="reply",
                    quelle="test",
                    link=job_changed.url,
                    jobcenter_last_reported_at=now - timedelta(days=2),
                    jobcenter_last_reported_ergebnis="",
                )
            )
            db.add(
                Application(
                    job_id=job_hidden.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=8),
                    unternehmen_name=job_hidden.company_name,
                    unternehmen_city=job_hidden.company_city,
                    stellenbeschreibung_title=job_hidden.title,
                    art_der_bewerbung=4,
                    ergebnis=None,
                    quelle="test",
                    link=job_hidden.url,
                    jobcenter_last_reported_at=now - timedelta(days=1),
                    jobcenter_last_reported_ergebnis="",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobcenter")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Jobcenter New Queue Row", html)
        self.assertIn("Jobcenter Changed Queue Row", html)
        self.assertNotIn("Jobcenter Hidden Queue Row", html)
        self.assertIn("Изменение", html)

    def test_jobcenter_manual_add_validation_keeps_panel_open(self):
        resp = self.client.post(
            "/jobcenter/add",
            data={
                "bewerbungsdatum": "2026-03-20",
                "unternehmen_name": "",
                "unternehmen_city": "Berlin",
                "stellenbeschreibung_title": "",
                "link": "https://example.org/manual",
                "ansprechpartner_name": "Alex",
                "ansprechpartner_kontakt": "alex@example.org",
                "art_der_bewerbung": "3",
                "ergebnis": "reply",
            },
        )
        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get("Location") or ""
        self.assertIn("/jobcenter?notice=", location)
        self.assertIn("open_manual=1", location)
        self.assertIn("manual_unternehmen_city=Berlin", location)

        page = self.client.get(location)
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('id="manualAddPanel"', html)
        self.assertNotIn('id="manualAddPanel" hidden', html)
        self.assertIn('value="Berlin"', html)
        self.assertIn('value="https://example.org/manual"', html)

    def test_jobcenter_manual_add_creates_active_user_application_and_action(self):
        resp = self.client.post(
            "/jobcenter/add",
            data={
                "bewerbungsdatum": "2026-03-20",
                "unternehmen_name": "Manual Jobcenter Co",
                "unternehmen_city": "Berlin",
                "stellenbeschreibung_title": "Manual Jobcenter Vacancy",
                "link": "https://example.org/manual-jobcenter",
                "ansprechpartner_name": "Alex",
                "ansprechpartner_kontakt": "alex@example.org",
                "art_der_bewerbung": "3",
                "ergebnis": "reply",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/jobcenter")

        db = self.Session()
        try:
            app_row = (
                db.query(Application)
                .filter(
                    Application.user_id == self.active_user_id,
                    Application.unternehmen_name == "Manual Jobcenter Co",
                    Application.stellenbeschreibung_title == "Manual Jobcenter Vacancy",
                )
                .first()
            )
            self.assertIsNotNone(app_row)
            self.assertEqual(3, app_row.art_der_bewerbung)
            self.assertEqual("reply", app_row.ergebnis)
            self.assertEqual("user_added", app_row.quelle)

            action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == app_row.job_id,
                    JobAction.user_id == self.active_user_id,
                    JobAction.action_type == "reply",
                )
                .first()
            )
            self.assertIsNotNone(action)
        finally:
            db.close()

    def test_jobcenter_manual_add_rejects_unsafe_external_link(self):
        resp = self.client.post(
            "/jobcenter/add",
            data={
                "bewerbungsdatum": "2026-03-20",
                "unternehmen_name": "Unsafe Manual Link Co",
                "unternehmen_city": "Berlin",
                "stellenbeschreibung_title": "Unsafe Manual Link Vacancy",
                "link": "javascript:alert(1)",
                "ansprechpartner_name": "Alex",
                "ansprechpartner_kontakt": "alex@example.org",
                "art_der_bewerbung": "4",
                "ergebnis": "",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            app_row = (
                db.query(Application)
                .filter(
                    Application.user_id == self.active_user_id,
                    Application.unternehmen_name == "Unsafe Manual Link Co",
                )
                .first()
            )
            self.assertIsNotNone(app_row)
            job = db.query(Job).filter(Job.id == app_row.job_id).first()
            self.assertIsNotNone(job)
            self.assertIsNone(app_row.link)
            self.assertIsNone(job.url)
        finally:
            db.close()

    def test_jobcenter_update_changes_active_user_application_and_action(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Jobcenter Update Route")
            app_row = Application(
                job_id=job.id,
                user_id=self.active_user_id,
                bewerbungsdatum=now - timedelta(days=2),
                unternehmen_name=job.company_name,
                unternehmen_city=job.company_city,
                stellenbeschreibung_title=job.title,
                art_der_bewerbung=4,
                ergebnis=None,
                quelle="test",
                link=job.url,
            )
            db.add(app_row)
            db.commit()
            app_id = app_row.id
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobcenter/update/{app_id}",
            data={
                "ansprechpartner_name": "Updated Contact",
                "ansprechpartner_kontakt": "updated@example.org",
                "bewerbungsdatum": "2026-05-01",
                "art_der_bewerbung": "3",
                "ergebnis": "interview",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get("Location"), "/jobcenter")

        db = self.Session()
        try:
            fresh = db.query(Application).filter(Application.id == app_id).first()
            self.assertIsNotNone(fresh)
            self.assertEqual("Updated Contact", fresh.ansprechpartner_name)
            self.assertEqual("updated@example.org", fresh.ansprechpartner_kontakt)
            self.assertEqual("2026-05-01", fresh.bewerbungsdatum.date().isoformat())
            self.assertEqual(3, fresh.art_der_bewerbung)
            self.assertEqual("interview", fresh.ergebnis)
            self.assertIsNotNone(fresh.ergebnis_datum)
            action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_id,
                    JobAction.user_id == self.active_user_id,
                    JobAction.action_type == "interview",
                )
                .first()
            )
            self.assertIsNotNone(action)
        finally:
            db.close()

    def test_jobcenter_report_create_blocks_incomplete_rows(self):
        now = utc_now_naive()
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Jobcenter Missing Company")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name="",
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=0,
                    ergebnis=None,
                    quelle="test",
                    link=job.url,
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.post("/jobcenter/reports/create", data={})
        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get("Location") or ""
        self.assertIn("/jobcenter?notice=", location)

        db = self.Session()
        try:
            self.assertIsNone(db.query(JobcenterReport).first())
        finally:
            db.close()

    def test_end_to_end_flow_moves_job_from_pipeline_to_waiting_and_jobcenter(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="End To End Vacancy")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        create_resp = self.client.post(
            f"/applications/drafts/{job_id}/create",
            data={},
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(create_resp.status_code, 200)

        llm_resp = self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(llm_resp.status_code, 200)

        review_resp = self.client.post(
            f"/applications/drafts/{job_id}/review",
            data={"section": "resume"},
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(review_resp.status_code, 200)
        self.assertEqual(review_resp.get_json()["status"], PIPELINE_STATUS_REVIEWED)

        start_resp = self.client.post(
            f"/jobs/{job_id}/pipeline-apply-in-progress",
            data={"next": f"/jobs/{job_id}"},
        )
        self.assertEqual(start_resp.status_code, 302)

        apply_resp = self.client.post(
            f"/jobs/{job_id}/apply",
            data={"next": "/jobs"},
        )
        self.assertEqual(apply_resp.status_code, 302)

        pipeline_resp = self.client.get("/applications/pipeline")
        self.assertEqual(pipeline_resp.status_code, 200)
        pipeline_html = pipeline_resp.get_data(as_text=True)
        self.assertNotIn("End To End Vacancy", pipeline_html)

        waiting_resp = self.client.get("/jobs/waiting")
        self.assertEqual(waiting_resp.status_code, 200)
        waiting_html = waiting_resp.get_data(as_text=True)
        self.assertIn("End To End Vacancy", waiting_html)

        jobcenter_resp = self.client.get("/jobcenter")
        self.assertEqual(jobcenter_resp.status_code, 200)
        jobcenter_html = jobcenter_resp.get_data(as_text=True)
        self.assertIn("End To End Vacancy", jobcenter_html)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, PIPELINE_STATUS_APPLIED)
            app_row = db.query(Application).filter(Application.job_id == job_id).first()
            self.assertIsNotNone(app_row)
        finally:
            db.close()

    def test_jobs_unapply_rolls_pipeline_back_to_new_when_no_draft_and_no_enrichment(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Unapply Rollback")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
            job_id = job.id
        finally:
            db.close()

        apply_resp = self.client.post(
            f"/jobs/{job_id}/apply",
            data={"next": "/jobs", "override_reason": "test direct apply"},
        )
        self.assertEqual(apply_resp.status_code, 302)

        unapply_resp = self.client.post(
            f"/jobs/{job_id}/unapply",
            data={"next": "/jobs"},
        )
        self.assertEqual(unapply_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, PIPELINE_STATUS_NEW)
            self.assertIsNone(row.status_reason)
            app_row = db.query(Application).filter(Application.job_id == row.job_id).first()
            self.assertIsNone(app_row)
            action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == row.job_id,
                    JobAction.action_type == "applied",
                )
                .first()
            )
            self.assertIsNone(action)
        finally:
            db.close()

    def test_jobs_unapply_creates_pipeline_item_when_missing_with_new_status(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Unapply Creates Pipeline")
            job_id = job.id
        finally:
            db.close()

        apply_resp = self.client.post(
            f"/jobs/{job_id}/apply",
            data={"next": "/jobs", "override_reason": "test direct apply"},
        )
        self.assertEqual(apply_resp.status_code, 302)

        db = self.Session()
        try:
            row_before = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id)
                .first()
            )
            self.assertIsNone(row_before)
            app_row_before = db.query(Application).filter(Application.job_id == job_id).first()
            self.assertIsNotNone(app_row_before)
        finally:
            db.close()

        unapply_resp = self.client.post(
            f"/jobs/{job_id}/unapply",
            data={"next": "/jobs"},
        )
        self.assertEqual(unapply_resp.status_code, 302)

        db = self.Session()
        try:
            row_after = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id)
                .first()
            )
            self.assertIsNotNone(row_after)
            self.assertEqual(row_after.status, PIPELINE_STATUS_NEW)
            self.assertEqual(row_after.created_by, "jobs_unapply")
            app_row_after = db.query(Application).filter(Application.job_id == job_id).first()
            self.assertIsNone(app_row_after)
            action_after = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_id,
                    JobAction.action_type == "applied",
                )
                .first()
            )
            self.assertIsNone(action_after)
        finally:
            db.close()

    def test_jobs_unapply_rolls_back_to_draft_ready_when_draft_exists(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Unapply Keep Draft")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            db.add(ApplicationDraft(job_id=job.id, user_id=self.active_user_id, resume_text="draft"))
            db.commit()
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        apply_resp = self.client.post(
            f"/jobs/{job_id}/apply-manual",
            data={"next": "/jobs", "override_reason": "test bypass for rollback"},
        )
        self.assertEqual(apply_resp.status_code, 302)

        unapply_resp = self.client.post(
            f"/jobs/{job_id}/unapply",
            data={"next": "/jobs"},
        )
        self.assertEqual(unapply_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, PIPELINE_STATUS_DRAFT_READY)
        finally:
            db.close()

    def test_jobs_unapply_rolls_back_to_enriched_when_enrichment_exists_without_draft(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Route Unapply Keep Enriched")
            job.vacancy_full_text = "full text"
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            db.commit()
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        apply_resp = self.client.post(
            f"/jobs/{job_id}/apply-manual",
            data={"next": "/jobs", "override_reason": "test bypass for rollback"},
        )
        self.assertEqual(apply_resp.status_code, 302)

        unapply_resp = self.client.post(
            f"/jobs/{job_id}/unapply",
            data={"next": "/jobs"},
        )
        self.assertEqual(unapply_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, PIPELINE_STATUS_ENRICHED)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_route_enrich_updates_job_full_text(self, mock_get):
        class _Resp:
            def __init__(self):
                self.status_code = 200
                self.url = "https://example.org/full/1"
                self.text = (
                    "<html><body><main><p>"
                    + ("Senior backend python engineer " * 40)
                    + "</p></main></body></html>"
                )
                self.headers = {"content-type": "text/html"}

        mock_get.return_value = _Resp()

        db = self.Session()
        try:
            job = _insert_job(db, source="user_added", title="Need Enrich")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/applications/pipeline/{item_id}/enrich",
            data={"next": "/applications/pipeline"},
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            fresh_job = db.query(Job).filter(Job.id == job_id).first()
            self.assertIsNotNone(fresh_job)
            self.assertEqual(fresh_job.enrichment_status, "ok")
            self.assertTrue((fresh_job.vacancy_full_text or "").startswith("Senior"))
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "enriched")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_route_enrich_without_next_returns_json(self, mock_get):
        class _Resp:
            def __init__(self):
                self.status_code = 200
                self.url = "https://example.org/full/2"
                self.text = (
                    "<html><body><main><p>"
                    + ("Backend engineer java spring " * 40)
                    + "</p></main></body></html>"
                )
                self.headers = {"content-type": "text/html"}

        mock_get.return_value = _Resp()

        db = self.Session()
        try:
            job = _insert_job(db, source="user_added", title="Need Enrich JSON")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(f"/applications/pipeline/{item_id}/enrich", data={})
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("ok"), True)
        self.assertEqual(payload.get("status"), "ok")
        self.assertEqual(payload.get("job_id"), job_id)
        self.assertEqual(payload.get("mode"), "http")
        self.assertIsNone(payload.get("timeout_sec"))
        self.assertTrue((payload.get("final_url") or "").startswith("https://example.org/full/2"))

    @patch("app.services.application_pipeline_enrichment.enrich_job_from_url")
    def test_route_enrich_jooble_is_blocked(self, mock_enrich):
        db = self.Session()
        try:
            job = _insert_job(db, source="jooble", title="Need Browser Enrich JSON")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
        finally:
            db.close()

        resp = self.client.post(f"/applications/pipeline/{item_id}/enrich", data={})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Обогащение отключено для этого источника.", resp.get_data(as_text=True))
        mock_enrich.assert_not_called()

    @patch("app.services.application_pipeline_enrichment.enrich_job_from_url")
    def test_route_enrich_indeed_is_blocked(self, mock_enrich):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Need Indeed Enrich JSON")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
        finally:
            db.close()

        resp = self.client.post(f"/applications/pipeline/{item_id}/enrich", data={})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Обогащение отключено для этого источника.", resp.get_data(as_text=True))
        mock_enrich.assert_not_called()

    def test_job_detail_contains_enrichment_details_block(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Enrich Block")
            job.enrichment_status = "failed"
            job.enrichment_source = "http"
            job.enrichment_error = "http 403"
            job.enriched_at = utc_now_naive()
            job.vacancy_full_text = "x" * 321
            job.vacancy_full_html = "<p>" + ("x" * 600) + "</p>"
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('id="job-enrichment-details"', html)
        self.assertIn('class="enrichment-summary-badge bad"', html)
        self.assertIn("Ошибка", html)
        self.assertIn("enrichment:", html)
        self.assertIn("http 403", html)
        self.assertIn("321", html)

    def test_job_detail_uses_ba_jobsource_external_id_as_effective_source_link(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail BA Source Link")
            job.url = None
            job.external_id = None
            db.add(
                JobSource(
                    job_id=job.id,
                    source="ba",
                    external_id="10000-7777777777-S",
                    url=None,
                    first_seen_at=utc_now_naive(),
                    last_seen_at=utc_now_naive(),
                )
            )
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn(
            "https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-7777777777-S",
            html,
        )

    def test_job_detail_shows_add_to_pipeline_when_item_missing(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Add To Pipeline")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn(f"/applications/pipeline/add/{job_id}", html)
        self.assertNotIn(f'action="/jobs/{job_id}/apply"', html)
        self.assertNotRegex(
            html,
            r'action="/applications/pipeline/\d+/enrich"',
        )
        self.assertIn("Следующий шаг", html)
        self.assertIn("Добавь вакансию в pipeline", html)

    def test_job_detail_shows_submit_readiness_before_apply_stage(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Submit Readiness Pending")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_REVIEWED
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    resume_text="ready resume",
                    letter_text="ready letter",
                )
            )
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Готовность к отправке", html)
        self.assertIn("Финальная отправка ещё не открыта.", html)
        self.assertIn("Заверши отклик в Workbench", html)

    def test_job_detail_shows_submit_ready_state_in_apply_in_progress(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Submit Ready")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_APPLY_IN_PROGRESS
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    resume_text="ready resume",
                    letter_text="ready letter",
                )
            )
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Можно подтверждать отправку.", html)
        self.assertIn("Если отклик уже отправлен, зафиксируй это", html)

    def test_job_detail_shows_hide_and_mark_inactive_actions(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Visibility Actions")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}?back=/jobs?show_inactive=1")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn(f'action="/jobs/{job_id}/hide"', html)
        self.assertIn(f'action="/jobs/{job_id}/delete"', html)
        self.assertIn("Не актуальна", html)
        self.assertIn('name="next" value="/jobs?show_inactive=1"', html)

    def test_jobs_delete_route_with_next_redirects_to_given_back_url(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Delete Redirect Detail Job")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/delete",
            data={"next": "/jobs?show_inactive=1"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith("/jobs?show_inactive=1"))

        db = self.Session()
        try:
            deleted_count = (
                db.query(JobAction)
                .filter(JobAction.job_id == job_id, JobAction.action_type == "deleted")
                .count()
            )
            self.assertEqual(deleted_count, 1)
        finally:
            db.close()

    def test_jobs_delete_route_does_not_delete_applied_job(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Delete Applied Guard Job")
            job_id = job.id
            self.assertTrue(
                mark_job_as_applied(
                    db,
                    job_id=job_id,
                    create_pipeline_if_missing=True,
                    pipeline_created_by="test",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/delete",
            data={"next": "/jobs?show_inactive=1"},
        )
        self.assertEqual(resp.status_code, 404)

        db = self.Session()
        try:
            deleted_count = (
                db.query(JobAction)
                .filter(JobAction.job_id == job_id, JobAction.action_type == "deleted")
                .count()
            )
            self.assertEqual(deleted_count, 0)
        finally:
            db.close()

    def test_job_detail_hides_delete_action_for_applied_job(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Applied Detail No Delete")
            job_id = job.id
            self.assertTrue(
                mark_job_as_applied(
                    db,
                    job_id=job_id,
                    create_pipeline_if_missing=True,
                    pipeline_created_by="test",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn(f'action="/jobs/{job_id}/delete"', html)

    def test_job_detail_shows_enrich_button_when_pipeline_item_exists(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Enrich Button")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertRegex(
            html,
            rf'action="/jobs/{job_id}/enrich"[\s\S]*?<button[\s\S]*?type="submit"(?![^>]*disabled)',
        )

    def test_job_detail_hides_enrich_button_for_jooble_pipeline_item(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="jooble", title="Detail Jooble Enrich Disabled")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn(f'action="/applications/pipeline/{item_id}/enrich"', html)

    def test_job_detail_hides_enrich_button_for_indeed_pipeline_item(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Detail Indeed Enrich Disabled")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn(f'action="/applications/pipeline/{item_id}/enrich"', html)

    def test_job_detail_shows_manual_description_form_when_missing_for_indeed(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Manual Description")
            job.url = "https://de.indeed.com/pagead/clk/dl?mo=r&ad=xyz"
            job.vacancy_full_text = None
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Ручное добавление описания вакансии", html)
        self.assertIn(f'action="/jobs/{job_id}/manual-description-save"', html)
        self.assertIn('name="manual_full_text"', html)
        self.assertIn('id="toggleManualDescBtn"', html)
        self.assertIn('id="manualDescPanel"', html)

    def test_job_detail_hides_add_to_pipeline_until_manual_description_saved(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Add Blocked")
            job.url = "https://de.indeed.com/pagead/clk/dl?mo=r&ad=xyz"
            job.vacancy_full_text = None
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn(f'action="/applications/pipeline/add/{job_id}"', html)
        self.assertIn("Ручное добавление описания вакансии", html)

    def test_jobs_list_disables_add_to_pipeline_until_manual_description_saved(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="jooble", title="Jooble Add Blocked")
            job.vacancy_full_text = None
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get("/jobs")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertRegex(
            html,
            rf'action="/applications/pipeline/add/{job_id}"[\s\S]*?<button[\s\S]*?type="submit"[^>]*disabled',
        )

    def test_pipeline_add_rejects_manual_description_sources_until_full_text_saved(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Pipeline Blocked")
            job.url = "https://de.indeed.com/pagead/clk/dl?mo=r&ad=xyz"
            job.vacancy_full_text = None
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/applications/pipeline/add/{job_id}",
            data={"next": "/jobs"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Вакансия еще не обогащена. Сначала сохраните полное ручное описание.", resp.get_data(as_text=True))

        db = self.Session()
        try:
            row = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id)
                .first()
            )
            self.assertIsNone(row)
        finally:
            db.close()

    def test_checked_pipeline_add_enforces_manual_description_preflight(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="jooble", title="Jooble Service Blocked")
            job.vacancy_full_text = None
            db.commit()

            with self.assertRaises(PipelineAddError) as ctx:
                add_job_to_pipeline_checked(db, job.id, created_by="test")

            self.assertEqual(ctx.exception.code, PIPELINE_ADD_ERROR_MANUAL_DESCRIPTION_REQUIRED)
            self.assertIsNone(
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job.id)
                .first()
            )
        finally:
            db.close()

    def test_job_detail_shows_edit_button_when_manual_description_exists_for_jooble(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="jooble", title="Jooble Manual Description Exists")
            job.vacancy_full_text = "Existing full text"
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Изменить описание вакансии", html)
        self.assertIn('id="toggleManualDescBtn"', html)
        self.assertIn(f'action="/jobs/{job_id}/manual-description-save"', html)
        self.assertIn(f'action="/jobs/{job_id}/edit"', html)
        self.assertIn(">Existing full text</pre>", html)
        self.assertLess(html.index("<h3>Описание</h3>"), html.index("Изменить описание вакансии"))

    def test_job_detail_edit_updates_visible_job_fields(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Old Parser Title")
            job.company_name = "Old Company"
            job.company_city = "Old City"
            job.location_text = "Old Location"
            job.country = "AT"
            job.vacancy_full_text = "Original full vacancy text"
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/edit",
            data={
                "title": "Corrected Backend Developer",
                "company_name": "Corrected GmbH",
                "company_city": "Bensheim",
                "country": "DE",
                "location_text": "Bensheim / Hybrid",
                "url": "https://example.com/corrected",
                "is_remote": "1",
                "description_text": "Corrected full vacancy description.",
                "next": f"/jobs/{job_id}",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            fresh = db.query(Job).filter(Job.id == job_id).first()
            self.assertEqual("Corrected Backend Developer", fresh.title)
            self.assertEqual("Corrected GmbH", fresh.company_name)
            self.assertEqual("Bensheim", fresh.company_city)
            self.assertEqual("Old Location", fresh.location_text)
            self.assertEqual("https://example.com/corrected", fresh.url)
            self.assertEqual(1, int(fresh.is_remote))
            self.assertEqual("AT", fresh.country)
            self.assertEqual("Original full vacancy text", fresh.vacancy_full_text)
        finally:
            db.close()

    def test_job_detail_hides_manual_description_form_for_non_supported_source(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="BA Manual Description Hidden")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Ручное добавление описания вакансии", html)
        self.assertIn(f'action="/jobs/{job_id}/manual-description-save"', html)

    def test_route_manual_description_save_updates_full_text_for_indeed(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Manual Description Save")
            job.url = "https://de.indeed.com/pagead/clk/dl?mo=r&ad=xyz"
            job.vacancy_full_text = None
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            db.commit()
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/manual-description-save",
            data={
                "manual_full_text": "Manual full description text for indeed vacancy.",
                "next": f"/jobs/{job_id}",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            fresh = db.query(Job).filter(Job.id == job_id).first()
            self.assertEqual(
                (fresh.vacancy_full_text or "").strip(),
                "Manual full description text for indeed vacancy.",
            )
            self.assertEqual(fresh.enrichment_status, "ok")
            self.assertEqual(fresh.enrichment_source, "manual_input")
            p_item = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(p_item)
            self.assertEqual(p_item.status, PIPELINE_STATUS_ENRICHED)
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('class="enrichment-summary-badge ok"', html)
        self.assertIn("Вручную", html)

    def test_route_manual_description_save_without_next_redirects_to_job_detail(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Manual Description Redirect")
            job.url = "https://de.indeed.com/pagead/clk/dl?mo=r&ad=xyz"
            job.vacancy_full_text = None
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            db.commit()
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/manual-description-save",
            data={
                "manual_full_text": "Manual full description text without next.",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith(f"/jobs/{job_id}"))

        db = self.Session()
        try:
            fresh = db.query(Job).filter(Job.id == job_id).first()
            self.assertEqual(
                (fresh.vacancy_full_text or "").strip(),
                "Manual full description text without next.",
            )
            p_item = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(p_item)
            self.assertEqual(p_item.status, PIPELINE_STATUS_ENRICHED)
        finally:
            db.close()

    def test_route_manual_description_save_rejects_non_supported_source(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="BA Manual Description Save")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/manual-description-save",
            data={"manual_full_text": "Some manual text"},
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            fresh = db.query(Job).filter(Job.id == job_id).first()
            self.assertEqual((fresh.vacancy_full_text or "").strip(), "Some manual text")
            self.assertEqual(fresh.enrichment_status, "ok")
            self.assertEqual(fresh.enrichment_source, "manual_input")
        finally:
            db.close()

    def test_route_manual_description_save_rejects_empty_text(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="indeed_email", title="Indeed Empty Manual Description")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/manual-description-save",
            data={"manual_full_text": "   "},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Описание вакансии пустое.", resp.get_data(as_text=True))


    def test_job_detail_shows_manual_apply_button_across_pipeline_stages(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Apply Guard")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        resp_before = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp_before.status_code, 200)
        html_before = resp_before.get_data(as_text=True)
        self.assertIn(f'action="/jobs/{job_id}/apply-manual"', html_before)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            row.status = "apply_in_progress"
            db.commit()
        finally:
            db.close()

        resp_after = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp_after.status_code, 200)
        html_after = resp_after.get_data(as_text=True)
        self.assertIn(f'action="/jobs/{job_id}/apply-manual"', html_after)
        self.assertNotIn(f'action="/jobs/{job_id}/pipeline-apply-in-progress"', html_after)

    def test_job_detail_shows_manual_apply_button_in_default_state(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Manual Apply Button")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn(f'action="/jobs/{job_id}/apply-manual"', html)

    def test_job_detail_places_apply_metadata_after_contact_facts(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Apply Metadata Placement")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        action_panel_idx = html.index('class="panel action-panel"')
        contact_idx = html.index('name="contact_name"')
        apply_button_idx = html.index('form="jobApplyMetadataForm"')
        apply_form_idx = html.index('id="jobApplyMetadataForm"')
        metadata_idx = html.index('name="apply_channel"')

        self.assertLess(action_panel_idx, apply_button_idx)
        self.assertLess(apply_button_idx, contact_idx)
        self.assertLess(contact_idx, apply_form_idx)
        self.assertGreater(metadata_idx, contact_idx)
        self.assertNotIn('name="apply_channel"', html[action_panel_idx:contact_idx])
        self.assertIn(f'action="/jobs/{job_id}/apply-metadata"', html)
        self.assertIn("Сохранить канал и заметку", html)
        self.assertIn(f'formaction="/jobs/{job_id}/apply-manual"', html)

    def test_job_detail_saves_apply_metadata_without_marking_applied(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Save Apply Metadata")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            app_row = Application(
                job_id=job.id,
                user_id=self.active_user_id,
                bewerbungsdatum=utc_now_naive(),
                unternehmen_name=job.company_name,
                stellenbeschreibung_title=job.title,
                art_der_bewerbung=4,
                quelle=job.source,
            )
            db.add(app_row)
            db.commit()
            job_id = job.id
            item_id = item.id
            app_id = app_row.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/apply-metadata",
            data={
                "next": f"/jobs/{job_id}",
                "apply_channel": "email",
                "apply_channel_detail": "maria@example.org",
                "user_note": "ask about remote days",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            item = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).one()
            app_row = db.query(Application).filter(Application.id == app_id).one()
            applied_action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_id,
                    JobAction.user_id == self.active_user_id,
                    JobAction.action_type == "applied",
                )
                .first()
            )
            self.assertEqual("email", item.apply_channel)
            self.assertEqual("maria@example.org", item.apply_channel_detail)
            self.assertEqual("ask about remote days", item.user_note)
            self.assertEqual("email", app_row.apply_channel)
            self.assertEqual("maria@example.org", app_row.apply_channel_detail)
            self.assertEqual("ask about remote days", app_row.user_note)
            self.assertEqual(PIPELINE_STATUS_NEW, item.status)
            self.assertIsNone(applied_action)
        finally:
            db.close()

    def test_job_detail_hides_override_inputs_until_gate_error(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail Hide Override Inputs")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn('name="override_reason"', html)

    def test_jobs_apply_blocked_from_job_detail_redirects_back_with_override_ui(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Apply Gate Redirect")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/apply",
            data={"next": f"/jobs/{job_id}"},
        )
        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get("Location") or ""
        self.assertIn(f"/jobs/{job_id}", location)
        self.assertIn("override_for=apply", location)

        detail_resp = self.client.get(location)
        self.assertEqual(detail_resp.status_code, 200)
        html = detail_resp.get_data(as_text=True)
        self.assertIn("Apply requires pipeline status", html)
        self.assertIn('name="override_reason"', html)
        self.assertIn("Отклик отправлен вручную", html)
        self.assertRegex(
            html,
            rf'action="/jobs/{job_id}/apply-manual"[\s\S]*?name="override_reason"',
        )

    def test_jobs_apply_manual_from_job_detail_succeeds_without_status_override(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Manual Apply Gate Redirect")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/apply-manual",
            data={"next": f"/jobs/{job_id}"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith(f"/jobs/{job_id}"))

    def test_job_detail_shows_fast_ats_export_after_review(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail ATS Export")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_REVIEWED
            db.add(ApplicationDraft(job_id=job.id, user_id=self.active_user_id, resume_text="ready draft"))
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("ATS-safe", html)
        self.assertIn("Экспорт PDF", html)
        self.assertIn('id="jobPdfStyleSelect"', html)
        self.assertIn('id="jobExportPdfLink"', html)
        self.assertIn('option value="ats"', html)
        self.assertNotIn('option value="modern"', html)
        self.assertNotIn('option value="classic"', html)
        self.assertNotIn('option value="compact"', html)
        self.assertIn(f'/applications/drafts/{job_id}/export.pdf?section=resume&style=ats', html)

    def test_job_detail_hides_fast_export_before_review(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Detail ATS Export Hidden Before Review")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_DRAFT_READY
            db.add(ApplicationDraft(job_id=job.id, user_id=self.active_user_id, resume_text="ready draft"))
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn('id="jobPdfStyleSelect"', html)
        self.assertNotIn('id="jobExportPdfLink"', html)

    def test_jobs_apply_manual_allows_recording_without_apply_in_progress(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Manual Apply Gate")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        blocked = self.client.post(
            f"/jobs/{job_id}/apply-manual",
            data={"next": "/jobs"},
        )
        self.assertEqual(blocked.status_code, 302)

    def test_jobs_apply_manual_sets_applied_and_syncs_pipeline(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Manual Apply Sync")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
            item_id = item.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/apply-manual",
            data={"next": "/jobs", "override_reason": "test manual apply override"},
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_id,
                    JobAction.action_type == "applied",
                )
                .first()
            )
            self.assertIsNotNone(action)

            app_row = db.query(Application).filter(Application.job_id == job_id).first()
            self.assertIsNotNone(app_row)

            pipeline_row = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.id == item_id)
                .first()
            )
            self.assertIsNotNone(pipeline_row)
            self.assertEqual(pipeline_row.status, PIPELINE_STATUS_APPLIED)
        finally:
            db.close()

    def test_job_returned_to_jobs_after_pipeline_cross_remove(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Hide Me")
            job_id = job.id
        finally:
            db.close()

        jobs_before = self.client.get("/jobs")
        self.assertEqual(jobs_before.status_code, 200)
        self.assertIn("Hide Me", jobs_before.get_data(as_text=True))

        add_resp = self.client.post(
            f"/applications/pipeline/add/{job_id}",
            data={"next": "/jobs"},
        )
        self.assertEqual(add_resp.status_code, 302)

        jobs_hidden = self.client.get("/jobs")
        self.assertEqual(jobs_hidden.status_code, 200)
        self.assertNotIn("Hide Me", jobs_hidden.get_data(as_text=True))

        db = self.Session()
        try:
            row = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id)
                .first()
            )
            self.assertIsNotNone(row)
            item_id = row.id
        finally:
            db.close()

        skip_resp = self.client.post(
            f"/applications/pipeline/{item_id}/remove",
            data={"reason": "not relevant", "next": "/jobs"},
        )
        self.assertEqual(skip_resp.status_code, 302)

        jobs_after = self.client.get("/jobs")
        self.assertEqual(jobs_after.status_code, 200)
        html = jobs_after.get_data(as_text=True)
        self.assertIn("Hide Me", html)
        self.assertIn("not relevant", html)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNone(row)
            skip_action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_id,
                    JobAction.action_type == "pipeline_skipped",
                )
                .order_by(JobAction.id.desc())
                .first()
            )
            self.assertIsNotNone(skip_action)
            payload = json.loads(skip_action.payload_json or "{}")
            self.assertEqual(payload.get("reason"), "not relevant")
        finally:
            db.close()

    def test_pipeline_remove_without_next_returns_json_without_redirect(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Remove Json Job")
            job_id = job.id
        finally:
            db.close()

        add_resp = self.client.post(
            f"/applications/pipeline/add/{job_id}",
            data={"next": "/applications/pipeline"},
        )
        self.assertEqual(add_resp.status_code, 302)

        db = self.Session()
        try:
            row = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id)
                .first()
            )
            self.assertIsNotNone(row)
            item_id = row.id
        finally:
            db.close()

        resp = self.client.post(
            f"/applications/pipeline/{item_id}/remove",
            data={"reason": "ui quick skip"},
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("ok"), True)
        self.assertEqual(payload.get("removed"), True)
        self.assertEqual(payload.get("item_id"), item_id)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNone(row)
            skip_action = (
                db.query(JobAction)
                .filter(
                    JobAction.job_id == job_id,
                    JobAction.action_type == "pipeline_skipped",
                )
                .order_by(JobAction.id.desc())
                .first()
            )
            self.assertIsNotNone(skip_action)
            payload = json.loads(skip_action.payload_json or "{}")
            self.assertEqual(payload.get("reason"), "ui quick skip")
        finally:
            db.close()
    def test_job_detail_pipeline_apply_in_progress_without_next_redirects_to_job_detail(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Pipeline Process No Next")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item.status = PIPELINE_STATUS_REVIEWED
            db.commit()
            item_id = item.id
            job_id = job.id
        finally:
            db.close()

        resp_apply = self.client.post(f"/jobs/{job_id}/pipeline-apply-in-progress", data={})
        self.assertEqual(resp_apply.status_code, 302)
        self.assertTrue((resp_apply.headers.get("Location") or "").endswith(f"/jobs/{job_id}"))

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, PIPELINE_STATUS_APPLY_IN_PROGRESS)
        finally:
            db.close()

    def test_job_detail_pipeline_process_route_rejects_missing_prereq(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Pipeline Process Guard Job")
            item, _ = add_job_to_pipeline(db, job.id, created_by="test")
            item_id = item.id
            job_id = job.id
        finally:
            db.close()

        resp = self.client.post(
            f"/jobs/{job_id}/pipeline-apply-in-progress",
            data={"next": f"/jobs/{job_id}"},
        )
        self.assertEqual(resp.status_code, 400)

        db = self.Session()
        try:
            row = db.query(ApplicationPipeline).filter(ApplicationPipeline.id == item_id).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "new")
        finally:
            db.close()

    def test_jobs_waiting_keeps_deleted_jobs_in_history(self):
        db = self.Session()
        try:
            job_visible = _insert_job(db, source="ba", title="Waiting Visible Job")
            job_deleted = _insert_job(db, source="ba", title="Waiting Deleted Job")
            now = utc_now_naive()
            db.add(
                Application(
                    job_id=job_visible.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_visible.company_name,
                    unternehmen_city=job_visible.company_city,
                    stellenbeschreibung_title=job_visible.title,
                    art_der_bewerbung=4,
                    quelle=job_visible.source,
                    link=job_visible.url,
                )
            )
            db.add(
                Application(
                    job_id=job_deleted.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_deleted.company_name,
                    unternehmen_city=job_deleted.company_city,
                    stellenbeschreibung_title=job_deleted.title,
                    art_der_bewerbung=4,
                    quelle=job_deleted.source,
                    link=job_deleted.url,
                )
            )
            db.add(
                JobAction(
                    job_id=job_deleted.id,
                    user_id=self.active_user_id,
                    action_type="deleted",
                    action_at=now,
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/waiting")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Waiting Visible Job", html)
        self.assertIn("Waiting Deleted Job", html)

    def test_jobs_processed_applies_selected_status_filters(self):
        db = self.Session()
        try:
            job_reply = _insert_job(db, source="ba", title="Processed Reply Job")
            job_offer = _insert_job(db, source="ba", title="Processed Offer Job")
            now = utc_now_naive()
            db.add(
                Application(
                    job_id=job_reply.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_reply.company_name,
                    unternehmen_city=job_reply.company_city,
                    stellenbeschreibung_title=job_reply.title,
                    art_der_bewerbung=4,
                    quelle=job_reply.source,
                    link=job_reply.url,
                    ergebnis="reply",
                )
            )
            db.add(
                Application(
                    job_id=job_offer.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_offer.company_name,
                    unternehmen_city=job_offer.company_city,
                    stellenbeschreibung_title=job_offer.title,
                    art_der_bewerbung=4,
                    quelle=job_offer.source,
                    link=job_offer.url,
                    ergebnis="offer",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/processed?show_offer=1")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Processed Offer Job", html)
        self.assertNotIn("Processed Reply Job", html)

    def test_jobs_processed_without_filters_shows_all_status_categories(self):
        db = self.Session()
        try:
            job_reply = _insert_job(db, source="ba", title="Processed Default Reply")
            job_offer = _insert_job(db, source="ba", title="Processed Default Offer")
            now = utc_now_naive()
            db.add(
                Application(
                    job_id=job_reply.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_reply.company_name,
                    unternehmen_city=job_reply.company_city,
                    stellenbeschreibung_title=job_reply.title,
                    art_der_bewerbung=4,
                    quelle=job_reply.source,
                    link=job_reply.url,
                    ergebnis="reply",
                )
            )
            db.add(
                Application(
                    job_id=job_offer.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_offer.company_name,
                    unternehmen_city=job_offer.company_city,
                    stellenbeschreibung_title=job_offer.title,
                    art_der_bewerbung=4,
                    quelle=job_offer.source,
                    link=job_offer.url,
                    ergebnis="offer",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/processed")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Processed Default Offer", html)
        self.assertNotIn("Processed Default Reply", html)

    def test_jobs_processed_has_pagination(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            for idx in range(25):
                job = _insert_job(db, source="ba", title=f"Processed Page Job {idx:02d}")
                db.add(
                    Application(
                        job_id=job.id,
                        user_id=self.active_user_id,
                        bewerbungsdatum=now - timedelta(days=idx),
                        unternehmen_name=job.company_name,
                        unternehmen_city=job.company_city,
                        stellenbeschreibung_title=job.title,
                        art_der_bewerbung=4,
                        quelle=job.source,
                        link=job.url,
                        ergebnis="rejected",
                    )
                )
            db.commit()
        finally:
            db.close()

        resp_page_1 = self.client.get("/jobs/processed?page=1")
        self.assertEqual(resp_page_1.status_code, 200)
        html_page_1 = resp_page_1.get_data(as_text=True)
        self.assertEqual(html_page_1.count("Processed Page Job"), 20)
        self.assertIn("page=2", html_page_1)

        resp_page_2 = self.client.get("/jobs/processed?page=2")
        self.assertEqual(resp_page_2.status_code, 200)
        html_page_2 = resp_page_2.get_data(as_text=True)
        self.assertEqual(html_page_2.count("Processed Page Job"), 5)

    def test_jobs_processed_supports_sorting(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            job_recent = _insert_job(db, source="ba", title="Processed Sort Recent")
            job_old = _insert_job(db, source="ba", title="Processed Sort Old")
            job_company = _insert_job(db, source="ba", title="Processed Sort Company")
            job_vacancy_z = _insert_job(db, source="ba", title="Z Processed Sort Vacancy")
            job_company.company_name = "A Company"
            job_recent.company_name = "Z Company"
            job_vacancy_z.company_name = "M Company"
            db.add(
                Application(
                    job_id=job_recent.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_recent.company_name,
                    unternehmen_city=job_recent.company_city,
                    stellenbeschreibung_title=job_recent.title,
                    art_der_bewerbung=4,
                    quelle=job_recent.source,
                    link=job_recent.url,
                    ergebnis="offer",
                )
            )
            db.add(
                Application(
                    job_id=job_old.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=10),
                    unternehmen_name=job_old.company_name,
                    unternehmen_city=job_old.company_city,
                    stellenbeschreibung_title=job_old.title,
                    art_der_bewerbung=4,
                    quelle=job_old.source,
                    link=job_old.url,
                    ergebnis="rejected",
                )
            )
            db.add(
                Application(
                    job_id=job_company.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=3),
                    unternehmen_name=job_company.company_name,
                    unternehmen_city=job_company.company_city,
                    stellenbeschreibung_title=job_company.title,
                    art_der_bewerbung=4,
                    quelle=job_company.source,
                    link=job_company.url,
                    ergebnis="rejected",
                )
            )
            db.add(
                Application(
                    job_id=job_vacancy_z.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name=job_vacancy_z.company_name,
                    unternehmen_city=job_vacancy_z.company_city,
                    stellenbeschreibung_title=job_vacancy_z.title,
                    art_der_bewerbung=4,
                    quelle=job_vacancy_z.source,
                    link=job_vacancy_z.url,
                    ergebnis="offer",
                )
            )
            db.commit()
        finally:
            db.close()

        resp_oldest = self.client.get("/jobs/processed?sort=oldest")
        self.assertEqual(resp_oldest.status_code, 200)
        html_oldest = resp_oldest.get_data(as_text=True)
        self.assertLess(html_oldest.find("Processed Sort Old"), html_oldest.find("Processed Sort Recent"))

        resp_company = self.client.get("/jobs/processed?sort=company")
        self.assertEqual(resp_company.status_code, 200)
        html_company = resp_company.get_data(as_text=True)
        self.assertLess(html_company.find("Processed Sort Company"), html_company.find("Processed Sort Recent"))

        resp_vacancy_desc = self.client.get("/jobs/processed?sort=vacancy_desc")
        self.assertEqual(resp_vacancy_desc.status_code, 200)
        html_vacancy_desc = resp_vacancy_desc.get_data(as_text=True)
        self.assertLess(html_vacancy_desc.find("Z Processed Sort Vacancy"), html_vacancy_desc.find("Processed Sort Company"))

        resp_result = self.client.get("/jobs/processed?sort=result")
        self.assertEqual(resp_result.status_code, 200)
        html_result = resp_result.get_data(as_text=True)
        self.assertLess(html_result.find("Processed Sort Recent"), html_result.find("Processed Sort Old"))

    def test_jobs_processed_supports_period_filter(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            recent_job = _insert_job(db, source="ba", title="Processed Period Recent")
            older_job = _insert_job(db, source="ba", title="Processed Period Older")
            oldest_job = _insert_job(db, source="ba", title="Processed Period Oldest")
            db.add(
                Application(
                    job_id=recent_job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=3),
                    unternehmen_name=recent_job.company_name,
                    unternehmen_city=recent_job.company_city,
                    stellenbeschreibung_title=recent_job.title,
                    art_der_bewerbung=4,
                    quelle=recent_job.source,
                    link=recent_job.url,
                    ergebnis="offer",
                )
            )
            db.add(
                Application(
                    job_id=older_job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=15),
                    unternehmen_name=older_job.company_name,
                    unternehmen_city=older_job.company_city,
                    stellenbeschreibung_title=older_job.title,
                    art_der_bewerbung=4,
                    quelle=older_job.source,
                    link=older_job.url,
                    ergebnis="rejected",
                )
            )
            db.add(
                Application(
                    job_id=oldest_job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=95),
                    unternehmen_name=oldest_job.company_name,
                    unternehmen_city=oldest_job.company_city,
                    stellenbeschreibung_title=oldest_job.title,
                    art_der_bewerbung=4,
                    quelle=oldest_job.source,
                    link=oldest_job.url,
                    ergebnis="offer",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/processed?period=7")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Processed Period Recent", html)
        self.assertNotIn("Processed Period Older", html)

        resp_90 = self.client.get("/jobs/processed?period=90")
        self.assertEqual(resp_90.status_code, 200)
        html_90 = resp_90.get_data(as_text=True)
        self.assertIn("Processed Period Recent", html_90)
        self.assertIn("Processed Period Older", html_90)
        self.assertNotIn("Processed Period Oldest", html_90)

    def test_jobs_processed_shows_reopen_action_for_no_response(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            no_response_job = _insert_job(db, source="ba", title="Processed No Response Action")
            rejected_job = _insert_job(db, source="ba", title="Processed Rejected Action")
            db.add(
                Application(
                    job_id=no_response_job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=30),
                    unternehmen_name=no_response_job.company_name,
                    unternehmen_city=no_response_job.company_city,
                    stellenbeschreibung_title=no_response_job.title,
                    art_der_bewerbung=4,
                    quelle=no_response_job.source,
                    link=no_response_job.url,
                )
            )
            db.add(
                Application(
                    job_id=rejected_job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=5),
                    unternehmen_name=rejected_job.company_name,
                    unternehmen_city=rejected_job.company_city,
                    stellenbeschreibung_title=rejected_job.title,
                    art_der_bewerbung=4,
                    quelle=rejected_job.source,
                    link=rejected_job.url,
                    ergebnis="rejected",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/processed")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Processed No Response Action", html)
        self.assertIn("Ответ пришел", html)
        self.assertIn('name="ergebnis"', html)

    def test_jobs_waiting_excludes_no_response_items(self):
        db = self.Session()
        try:
            job_fresh = _insert_job(db, source="ba", title="Waiting Fresh Job")
            job_reply = _insert_job(db, source="ba", title="Waiting Reply Job")
            job_interview = _insert_job(db, source="ba", title="Waiting Interview Job")
            job_stale = _insert_job(db, source="ba", title="Waiting No Response Job")
            now = utc_now_naive()
            db.add(
                Application(
                    job_id=job_fresh.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_fresh.company_name,
                    unternehmen_city=job_fresh.company_city,
                    stellenbeschreibung_title=job_fresh.title,
                    art_der_bewerbung=4,
                    quelle=job_fresh.source,
                    link=job_fresh.url,
                )
            )
            db.add(
                Application(
                    job_id=job_reply.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=2),
                    unternehmen_name=job_reply.company_name,
                    unternehmen_city=job_reply.company_city,
                    stellenbeschreibung_title=job_reply.title,
                    art_der_bewerbung=4,
                    quelle=job_reply.source,
                    link=job_reply.url,
                    ergebnis="reply",
                )
            )
            db.add(
                Application(
                    job_id=job_interview.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=4),
                    unternehmen_name=job_interview.company_name,
                    unternehmen_city=job_interview.company_city,
                    stellenbeschreibung_title=job_interview.title,
                    art_der_bewerbung=4,
                    quelle=job_interview.source,
                    link=job_interview.url,
                    ergebnis="interview",
                )
            )
            db.add(
                Application(
                    job_id=job_stale.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=30),
                    unternehmen_name=job_stale.company_name,
                    unternehmen_city=job_stale.company_city,
                    stellenbeschreibung_title=job_stale.title,
                    art_der_bewerbung=4,
                    quelle=job_stale.source,
                    link=job_stale.url,
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/waiting")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Waiting Fresh Job", html)
        self.assertIn("Waiting Reply Job", html)
        self.assertIn("Waiting Interview Job", html)
        self.assertNotIn("Waiting No Response Job", html)

    def test_jobs_waiting_has_pagination(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            for idx in range(25):
                job = _insert_job(db, source="ba", title=f"Waiting Page Job {idx:02d}")
                db.add(
                    Application(
                        job_id=job.id,
                        user_id=self.active_user_id,
                        bewerbungsdatum=now - timedelta(days=min(idx, 10)),
                        unternehmen_name=job.company_name,
                        unternehmen_city=job.company_city,
                        stellenbeschreibung_title=job.title,
                        art_der_bewerbung=4,
                        quelle=job.source,
                        link=job.url,
                    )
                )
            db.commit()
        finally:
            db.close()

        resp_page_1 = self.client.get("/jobs/waiting?page=1")
        self.assertEqual(resp_page_1.status_code, 200)
        html_page_1 = resp_page_1.get_data(as_text=True)
        self.assertEqual(html_page_1.count("Waiting Page Job"), 20)
        self.assertIn("page=2", html_page_1)

        resp_page_2 = self.client.get("/jobs/waiting?page=2")
        self.assertEqual(resp_page_2.status_code, 200)
        html_page_2 = resp_page_2.get_data(as_text=True)
        self.assertEqual(html_page_2.count("Waiting Page Job"), 5)

    def test_jobs_waiting_action_required_overrides_status_checkboxes(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            waiting_old = _insert_job(db, source="ba", title="Waiting Action Old")
            reply_job = _insert_job(db, source="ba", title="Waiting Action Reply")
            waiting_fresh = _insert_job(db, source="ba", title="Waiting Action Fresh")
            db.add(
                Application(
                    job_id=waiting_old.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=8),
                    unternehmen_name=waiting_old.company_name,
                    unternehmen_city=waiting_old.company_city,
                    stellenbeschreibung_title=waiting_old.title,
                    art_der_bewerbung=4,
                    quelle=waiting_old.source,
                    link=waiting_old.url,
                )
            )
            db.add(
                Application(
                    job_id=reply_job.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name=reply_job.company_name,
                    unternehmen_city=reply_job.company_city,
                    stellenbeschreibung_title=reply_job.title,
                    art_der_bewerbung=4,
                    quelle=reply_job.source,
                    link=reply_job.url,
                    ergebnis="reply",
                )
            )
            db.add(
                Application(
                    job_id=waiting_fresh.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name=waiting_fresh.company_name,
                    unternehmen_city=waiting_fresh.company_city,
                    stellenbeschreibung_title=waiting_fresh.title,
                    art_der_bewerbung=4,
                    quelle=waiting_fresh.source,
                    link=waiting_fresh.url,
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/jobs/waiting?show_waiting=1&show_action_required=1")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Waiting Action Old", html)
        self.assertIn("Waiting Action Reply", html)
        self.assertNotIn("Waiting Action Fresh", html)

    def test_jobs_waiting_supports_sorting(self):
        db = self.Session()
        try:
            now = utc_now_naive()
            job_recent = _insert_job(db, source="ba", title="Waiting Sort Recent")
            job_old = _insert_job(db, source="ba", title="Waiting Sort Old")
            job_company = _insert_job(db, source="ba", title="Waiting Sort Company")
            job_vacancy_z = _insert_job(db, source="ba", title="Z Waiting Sort Vacancy")
            job_company.company_name = "A Company"
            job_recent.company_name = "Z Company"
            job_vacancy_z.company_name = "M Company"
            db.add(
                Application(
                    job_id=job_recent.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now,
                    unternehmen_name=job_recent.company_name,
                    unternehmen_city=job_recent.company_city,
                    stellenbeschreibung_title=job_recent.title,
                    art_der_bewerbung=4,
                    quelle=job_recent.source,
                    link=job_recent.url,
                )
            )
            db.add(
                Application(
                    job_id=job_old.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=10),
                    unternehmen_name=job_old.company_name,
                    unternehmen_city=job_old.company_city,
                    stellenbeschreibung_title=job_old.title,
                    art_der_bewerbung=4,
                    quelle=job_old.source,
                    link=job_old.url,
                )
            )
            db.add(
                Application(
                    job_id=job_company.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=3),
                    unternehmen_name=job_company.company_name,
                    unternehmen_city=job_company.company_city,
                    stellenbeschreibung_title=job_company.title,
                    art_der_bewerbung=4,
                    quelle=job_company.source,
                    link=job_company.url,
                )
            )
            db.add(
                Application(
                    job_id=job_vacancy_z.id,
                    user_id=self.active_user_id,
                    bewerbungsdatum=now - timedelta(days=1),
                    unternehmen_name=job_vacancy_z.company_name,
                    unternehmen_city=job_vacancy_z.company_city,
                    stellenbeschreibung_title=job_vacancy_z.title,
                    art_der_bewerbung=4,
                    quelle=job_vacancy_z.source,
                    link=job_vacancy_z.url,
                )
            )
            db.commit()
        finally:
            db.close()

        resp_oldest = self.client.get("/jobs/waiting?sort=oldest")
        self.assertEqual(resp_oldest.status_code, 200)
        html_oldest = resp_oldest.get_data(as_text=True)
        self.assertLess(html_oldest.find("Waiting Sort Old"), html_oldest.find("Waiting Sort Recent"))

        resp_company = self.client.get("/jobs/waiting?sort=company")
        self.assertEqual(resp_company.status_code, 200)
        html_company = resp_company.get_data(as_text=True)
        self.assertLess(html_company.find("Waiting Sort Company"), html_company.find("Waiting Sort Recent"))

        resp_company_desc = self.client.get("/jobs/waiting?sort=company_desc")
        self.assertEqual(resp_company_desc.status_code, 200)
        html_company_desc = resp_company_desc.get_data(as_text=True)
        self.assertLess(html_company_desc.find("Waiting Sort Recent"), html_company_desc.find("Waiting Sort Company"))

        resp_vacancy_desc = self.client.get("/jobs/waiting?sort=vacancy_desc")
        self.assertEqual(resp_vacancy_desc.status_code, 200)
        html_vacancy_desc = resp_vacancy_desc.get_data(as_text=True)
        self.assertLess(html_vacancy_desc.find("Z Waiting Sort Vacancy"), html_vacancy_desc.find("Waiting Sort Company"))

    def test_jobs_list_has_no_legacy_role_filter(self):
        db = self.Session()
        try:
            _insert_job(db, source="ba", title="Backend Visible Job")
            _insert_job(db, source="ba", title="Operations Visible Job")
            _insert_job(db, source="ba", title="Unknown Role Job")
            db.commit()
        finally:
            db.close()

        resp_default = self.client.get("/jobs")
        self.assertEqual(resp_default.status_code, 200)
        html_default = resp_default.get_data(as_text=True)
        self.assertIn("Backend Visible Job", html_default)
        self.assertIn("Operations Visible Job", html_default)
        self.assertIn("Unknown Role Job", html_default)
        self.assertNotIn("Только backend", html_default)

    def test_jobs_hide_unhide_routes_toggle_hidden_action(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Hide Toggle Job")
            job_id = job.id
        finally:
            db.close()

        resp_hide = self.client.post(f"/jobs/{job_id}/hide", data={"next": "/jobs"})
        self.assertEqual(resp_hide.status_code, 302)

        db = self.Session()
        try:
            hidden_count = (
                db.query(JobAction)
                .filter(JobAction.job_id == job_id, JobAction.action_type == "hidden")
                .count()
            )
            self.assertEqual(hidden_count, 1)
        finally:
            db.close()

        resp_hide_second = self.client.post(f"/jobs/{job_id}/hide", data={"next": "/jobs"})
        self.assertEqual(resp_hide_second.status_code, 302)

        db = self.Session()
        try:
            hidden_count_second = (
                db.query(JobAction)
                .filter(JobAction.job_id == job_id, JobAction.action_type == "hidden")
                .count()
            )
            self.assertEqual(hidden_count_second, 1)
        finally:
            db.close()

        resp_unhide = self.client.post(f"/jobs/{job_id}/unhide", data={"next": "/jobs"})
        self.assertEqual(resp_unhide.status_code, 302)

        db = self.Session()
        try:
            hidden_left = (
                db.query(JobAction)
                .filter(JobAction.job_id == job_id, JobAction.action_type == "hidden")
                .count()
            )
            self.assertEqual(hidden_left, 0)
        finally:
            db.close()

    def test_jobs_hide_missing_job_returns_404(self):
        resp = self.client.post("/jobs/999999/hide", data={"next": "/jobs"})
        self.assertEqual(resp.status_code, 404)

    def test_jobs_mutation_routes_reject_unassigned_job(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Unassigned Route Mutation")
            job_id = int(job.id)
            db.query(UserJob).filter(UserJob.job_id == job_id).delete()
            db.commit()
        finally:
            db.close()

        for suffix in ("hide", "delete", "reactivate", "mark-unavailable"):
            resp = self.client.post(f"/jobs/{job_id}/{suffix}", data={"next": "/jobs"})
            self.assertEqual(resp.status_code, 404, suffix)

        db = self.Session()
        try:
            self.assertEqual(db.query(JobAction).filter(JobAction.job_id == job_id).count(), 0)
            job = db.query(Job).filter(Job.id == job_id).first()
            self.assertIsNotNone(job)
            self.assertNotEqual("unavailable", (job.availability_status or "").strip().lower())
        finally:
            db.close()

    def test_jobs_delete_route_is_idempotent(self):
        db = self.Session()
        try:
            job = _insert_job(db, source="ba", title="Delete Idempotent Job")
            job_id = job.id
        finally:
            db.close()

        resp_delete = self.client.post(f"/jobs/{job_id}/delete", data={"next": "/jobs"})
        self.assertEqual(resp_delete.status_code, 302)
        resp_delete_second = self.client.post(f"/jobs/{job_id}/delete", data={"next": "/jobs"})
        self.assertEqual(resp_delete_second.status_code, 302)

        db = self.Session()
        try:
            deleted_count = (
                db.query(JobAction)
                .filter(JobAction.job_id == job_id, JobAction.action_type == "deleted")
                .count()
            )
            self.assertEqual(deleted_count, 1)
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()


