import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from werkzeug.datastructures import MultiDict

from app.main import app
import app.web.routes.settings as settings_routes
from app.i18n import T
from app.models import Job, User, UserJob, UserSearchSettings
from app.services.normalize import make_fingerprint
from app.services.filter_profiles import load_active_filter_terms
from app.services.settings import (
    collect_filter_settings_form,
    collect_scoring_settings_form,
    collect_search_settings_form,
)
from app.services.time_utils import utc_now_naive
from app.services.user_search_settings import load_active_user_search_settings
from tests.db_testkit import build_test_sessionmaker


class SettingsSearchRouteTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self.original_session_local = settings_routes.SessionLocal
        settings_routes.SessionLocal = self.Session

    def tearDown(self):
        settings_routes.SessionLocal = self.original_session_local
        self.engine.dispose()

    def test_settings_form_collectors_normalize_route_payloads(self):
        search_payload = collect_search_settings_form(
            MultiDict(
                [
                    ("settings_section", "common"),
                    ("city", "Bensheim"),
                    ("radius_km", "50"),
                    ("keywords", "Python"),
                    ("enabled_sources", "ba"),
                    ("enabled_sources", "jooble"),
                ]
            )
        )
        self.assertEqual(search_payload["city"], "Bensheim")
        self.assertEqual(search_payload["radius_km_raw"], "50")
        self.assertEqual(search_payload["enabled_sources"], ["ba", "jooble"])

        gmail_payload = collect_search_settings_form(
            MultiDict(
                [
                    ("settings_section", "gmail"),
                    ("enabled_sources", "gmail"),
                    ("gmail_query", "newer_than:30d"),
                ]
            )
        )
        self.assertIsNone(gmail_payload["enabled_sources"])
        self.assertEqual(gmail_payload["gmail_query"], "newer_than:30d")

        self.assertEqual(
            collect_filter_settings_form({"exclude_terms": "pflege"}),
            {"exclude_terms_raw": "pflege", "exclude_partial_terms_raw": ""},
        )
        self.assertEqual(
            collect_scoring_settings_form({"score_penalty_terms": "senior: -5"}),
            {"score_bonus_terms_raw": "", "score_penalty_terms_raw": "senior: -5"},
        )

    def test_invalid_scoring_format_returns_error_and_does_not_save(self):
        resp = self.client.post(
            "/settings/scoring",
            data={
                "score_bonus_terms": "python|java:10",
                "score_penalty_terms": "senior: -20",
            },
        )
        self.assertEqual(resp.status_code, 400)
        body = resp.get_data(as_text=True)
        self.assertIn("Разделитель | не поддерживается", body)

        db = self.Session()
        try:
            active_terms = load_active_filter_terms(db)
            bonus_terms = list(active_terms.get("score_bonus_terms") or [])
            self.assertFalse(
                any(
                    str(item.get("term") or "") == "python|java" for item in bonus_terms
                )
            )
        finally:
            db.close()

    def test_invalid_filter_format_returns_error_and_does_not_save(self):
        resp = self.client.post(
            "/settings/filters",
            data={
                "exclude_terms": "definitelyunique|bad",
                "exclude_partial_terms": "pflege",
            },
        )
        self.assertEqual(resp.status_code, 400)
        body = resp.get_data(as_text=True)
        self.assertIn("definitelyunique|bad", body)

        db = self.Session()
        try:
            active_terms = load_active_filter_terms(db)
            exclude_terms = list(active_terms.get("exclude_terms") or [])
            self.assertFalse(
                any(str(item) == "definitelyunique" for item in exclude_terms)
            )
        finally:
            db.close()

    def test_filter_save_rescores_exclusions_immediately(self):
        db = self.Session()
        try:
            user = User(name="Filter User", jobcenter_aktenzeichen="F-1", is_active=1)
            db.add(user)
            db.commit()
            db.refresh(user)
            now = utc_now_naive()
            title = "Apotheker (m/w/d)"
            company = "ACME"
            job = Job(
                source="ba",
                external_id="filter-apotheker",
                fingerprint=make_fingerprint(company, title),
                title=title,
                company_name=company,
                company_city="Berlin",
                company_site=None,
                location_text="Berlin",
                country="DE",
                is_remote=0,
                distance_km=None,
                url="https://example.org/filter-apotheker",
                description_text="desc",
                description_html=None,
                salary_text=None,
                source_meta_json=None,
                language_guess="de",
                seniority_guess="mid",
                employment_type_guess=None,
                tags_json=None,
                score=0.0,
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
            db.flush()
            db.add(UserJob(user_id=int(user.id), job_id=int(job.id), score=0.0, is_excluded=0))
            db.commit()
            job_id = int(job.id)
            user_id = int(user.id)
        finally:
            db.close()

        resp = self.client.post(
            "/settings/filters",
            data={
                "exclude_terms": "аpotheker",
                "exclude_partial_terms": "",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            user_job = (
                db.query(UserJob)
                .filter(UserJob.user_id == user_id, UserJob.job_id == job_id)
                .first()
            )
            self.assertIsNotNone(user_job)
            self.assertEqual(int(user_job.is_excluded or 0), 1)
        finally:
            db.close()

    def test_scoring_save_rescores_scores_immediately(self):
        db = self.Session()
        try:
            user = User(name="Scoring User", jobcenter_aktenzeichen="S-1", is_active=1)
            db.add(user)
            db.commit()
            db.refresh(user)
            now = utc_now_naive()
            title = "Backend Engineer"
            company = "ACME"
            job = Job(
                source="ba",
                external_id="scoring-python",
                fingerprint=make_fingerprint(company, title),
                title=title,
                company_name=company,
                company_city="Berlin",
                company_site=None,
                location_text="Berlin",
                country="DE",
                is_remote=0,
                distance_km=None,
                url="https://example.org/scoring-python",
                description_text="Python APIs",
                description_html=None,
                salary_text=None,
                source_meta_json=None,
                language_guess="de",
                seniority_guess="mid",
                employment_type_guess=None,
                tags_json=None,
                score=0.0,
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
            db.flush()
            db.add(UserJob(user_id=int(user.id), job_id=int(job.id), score=0.0, is_excluded=0))
            db.commit()
            job_id = int(job.id)
            user_id = int(user.id)
        finally:
            db.close()

        resp = self.client.post(
            "/settings/scoring",
            data={
                "score_bonus_terms": "python: 25",
                "score_penalty_terms": "",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            user_job = (
                db.query(UserJob)
                .filter(UserJob.user_id == user_id, UserJob.job_id == job_id)
                .first()
            )
            self.assertIsNotNone(user_job)
            self.assertEqual(float(user_job.score or 0.0), 25.0)
        finally:
            db.close()

    def test_common_search_settings_save_enabled_sources_for_active_user(self):
        resp = self.client.post(
            "/settings/search",
            data={
                "settings_section": "common",
                "city": "Bensheim",
                "radius_km": "100",
                "arbeitnow_city_targets": "Mannheim",
                "keywords": "Python",
                "ba_branche": "",
                "enabled_sources": ["ba", "jooble"],
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            row = (
                db.query(UserSearchSettings)
                .order_by(UserSearchSettings.id.asc())
                .first()
            )
            self.assertIsNotNone(row)
            self.assertEqual(row.enabled_sources_csv, "ba,jooble")
        finally:
            db.close()

    def test_search_settings_shows_translation_placeholder(self):
        page_resp = self.client.get("/settings/search")
        self.assertEqual(page_resp.status_code, 200)
        html = page_resp.get_data(as_text=True)
        self.assertIn(T["translation.placeholder.title"], html)
        self.assertNotIn('name="vacancy_translation_enabled"', html)

    def test_saved_notices_are_marked_for_auto_dismiss(self):
        for notice in ("filters_saved", "scoring_saved"):
            with self.subTest(notice=notice):
                page_resp = self.client.get(f"/settings/search?notice={notice}")
                self.assertEqual(page_resp.status_code, 200)
                html = page_resp.get_data(as_text=True)
                self.assertIn('data-auto-dismiss-ms="60000"', html)

    def test_gmail_settings_save_preserves_enabled_sources(self):
        self.client.post(
            "/settings/search",
            data={
                "settings_section": "common",
                "city": "Bensheim",
                "radius_km": "100",
                "arbeitnow_city_targets": "Mannheim",
                "keywords": "Python",
                "ba_branche": "",
                "enabled_sources": ["ba", "jooble"],
            },
        )

        resp = self.client.post(
            "/settings/search",
            data={
                "settings_section": "gmail",
                "gmail_max_messages": "25",
                "gmail_label": "",
                "gmail_query": "",
                "gmail_credentials_file": "",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            row = (
                db.query(UserSearchSettings)
                .order_by(UserSearchSettings.id.asc())
                .first()
            )
            self.assertIsNotNone(row)
            self.assertEqual(row.enabled_sources_csv, "ba,jooble")
        finally:
            db.close()

    def test_gmail_without_token_file_is_not_enabled_or_selectable(self):
        with TemporaryDirectory() as tmp_dir:
            credentials_file = Path(tmp_dir) / "gmail_credentials.json"
            credentials_file.write_text('{"installed":{}}', encoding="utf-8")

            resp = self.client.post(
                "/settings/search",
                data={
                    "settings_section": "gmail",
                    "gmail_max_messages": "25",
                    "gmail_label": "jobhunt_ingest",
                    "gmail_query": "from:(alerts@example.test)",
                    "gmail_credentials_file": str(credentials_file),
                },
            )
            self.assertEqual(resp.status_code, 302)

            db = self.Session()
            try:
                cfg = load_active_user_search_settings(db)
                self.assertFalse(bool(cfg.get("enabled")))
                self.assertIn(
                    "gmail_token_file_not_found", list(cfg.get("errors") or [])
                )
                row = (
                    db.query(UserSearchSettings)
                    .order_by(UserSearchSettings.id.asc())
                    .first()
                )
                self.assertIsNotNone(row)
                self.assertEqual("from:(alerts@example.test)", row.gmail_query)
                self.assertEqual("", str(row.gmail_token_file or ""))
            finally:
                db.close()

            page_resp = self.client.get("/settings/search")
            self.assertEqual(page_resp.status_code, 200)
            html = page_resp.get_data(as_text=True)
            self.assertIn('name="gmail_query"', html)
            self.assertIn("from:(alerts@example.test)", html)
            self.assertNotIn('name="gmail_token_file"', html)
            self.assertNotIn('name="enabled_sources" value="gmail"', html)

    def test_gmail_with_sibling_token_file_is_selectable(self):
        with TemporaryDirectory() as tmp_dir:
            credentials_file = Path(tmp_dir) / "gmail_credentials.json"
            token_file = Path(tmp_dir) / "gmail_token.json"
            credentials_file.write_text('{"installed":{}}', encoding="utf-8")
            token_file.write_text("{}", encoding="utf-8")

            resp = self.client.post(
                "/settings/search",
                data={
                    "settings_section": "gmail",
                    "gmail_max_messages": "25",
                    "gmail_label": "jobhunt_ingest",
                    "gmail_query": "newer_than:30d",
                    "gmail_credentials_file": str(credentials_file),
                },
            )
            self.assertEqual(resp.status_code, 302)

            db = self.Session()
            try:
                cfg = load_active_user_search_settings(db)
                self.assertTrue(bool(cfg.get("enabled")))
                self.assertEqual([], list(cfg.get("errors") or []))
                row = (
                    db.query(UserSearchSettings)
                    .order_by(UserSearchSettings.id.asc())
                    .first()
                )
                self.assertIsNotNone(row)
                self.assertEqual("newer_than:30d", row.gmail_query)
                self.assertEqual("", str(row.gmail_token_file or ""))
            finally:
                db.close()

            page_resp = self.client.get("/settings/search")
            self.assertEqual(page_resp.status_code, 200)
            html = page_resp.get_data(as_text=True)
            self.assertNotIn('name="gmail_token_file"', html)
            self.assertIn('name="enabled_sources" value="gmail"', html)


if __name__ == "__main__":
    unittest.main()
