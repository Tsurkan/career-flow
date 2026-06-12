import unittest
from datetime import timedelta
from unittest.mock import patch

from app.models import Job
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.vacancy_enrichment import (
    ENRICH_STATUS_FAILED,
    ENRICH_STATUS_OK,
    ENRICH_STATUS_TOO_SHORT,
    auto_enrich_pause_reason,
    enrich_job_from_url,
    is_manual_description_source_allowed,
    is_auto_enrich_allowed,
    reset_auto_enrich_retry_state,
)
from tests.db_testkit import build_test_sessionmaker


def _insert_job(
    db,
    *,
    url: str,
    source: str = "ba",
    external_id: str = "ext-1",
    description_text: str = "short source desc",
    description_html: str | None = None,
) -> Job:
    now = utc_now_naive()
    title = "Backend Engineer"
    company = "ACME"
    fp = make_fingerprint(company, title)
    job = Job(
        source=source,
        external_id=external_id,
        fingerprint=fp,
        title=title,
        company_name=company,
        company_city="Berlin",
        company_site=None,
        location_text="Berlin",
        country="DE",
        is_remote=0,
        distance_km=None,
        url=url,
        description_text=description_text,
        description_html=description_html,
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
    return job


class _Resp:
    def __init__(self, status_code: int, text: str, *, url: str, content_type: str = "text/html"):
        self.status_code = status_code
        self.text = text
        self.url = url
        self.headers = {"content-type": content_type}


class VacancyEnrichmentTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_is_manual_description_source_allowed(self):
        self.assertTrue(is_manual_description_source_allowed("indeed_email"))
        self.assertTrue(is_manual_description_source_allowed("jooble"))
        self.assertTrue(is_manual_description_source_allowed("ba"))
        self.assertTrue(is_manual_description_source_allowed("user_added"))
        self.assertTrue(is_manual_description_source_allowed(None))

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_job_ok(self, mock_get):
        html = "<html><body><main><h1>Role</h1><p>" + ("Python backend " * 50) + "</p></main></body></html>"
        mock_get.return_value = _Resp(200, html, url="https://example.org/job/1")
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/1", source="jooble", external_id="j-1")
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertTrue((fresh.vacancy_full_text or "").startswith("Role"))
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_OK)
            self.assertEqual(fresh.enrichment_source, "http")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_job_too_short(self, mock_get):
        mock_get.return_value = _Resp(
            200,
            "<html><body><main><p>short text</p></main></body></html>",
            url="https://example.org/job/2",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/2", source="jooble", external_id="j-2")
            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_TOO_SHORT)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_TOO_SHORT)
            self.assertTrue((fresh.vacancy_full_text or "").startswith("short"))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_job_too_short_prefers_existing_longer_full_text(self, mock_get):
        mock_get.return_value = _Resp(
            200,
            "<html><body><main><p>short text</p></main></body></html>",
            url="https://example.org/job/2b",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/2b", source="jooble", external_id="j-2b")
            existing = ("Existing long full text for backend vacancy with python java sql. " * 8).strip()
            job.vacancy_full_text = existing
            job.vacancy_full_html = "<main><p>" + existing + "</p></main>"
            job.enrichment_status = ENRICH_STATUS_OK
            job.enrichment_source = "http"
            db.commit()

            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_OK)
            self.assertEqual((fresh.vacancy_full_text or "").strip(), existing)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_job_long_noise_text_is_failed_by_quality_checks(self, mock_get):
        noisy_line = (
            "Please enable JavaScript. Cookie settings and privacy policy. "
            "Captcha check by cloudflare verify you are human. "
        )
        mock_get.return_value = _Resp(
            200,
            "<html><body><main><p>" + (noisy_line * 8) + "</p></main></body></html>",
            url="https://example.org/job/noisy",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/noisy", source="user_added", external_id="m-noisy")
            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_FAILED)
            self.assertIn("noise_markers", (fresh.enrichment_error or ""))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_job_long_repeated_lines_is_failed_by_quality_checks(self, mock_get):
        repeated = "Repeated boilerplate line for scraping quality gate."
        html = "<html><body><main>" + ("<p>" + repeated + "</p>") * 8 + "</main></body></html>"
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://example.org/job/repeated",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/repeated", source="user_added", external_id="m-repeat")
            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_FAILED)
            self.assertIn("repeated_lines", (fresh.enrichment_error or ""))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_job_http_404_marks_vacancy_unavailable(self, mock_get):
        mock_get.return_value = _Resp(
            404,
            "<html><body><h1>Not found</h1></body></html>",
            url="https://example.org/job/404",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/404", source="user_added", external_id="m-404")
            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertIn("vacancy unavailable", (fresh.enrichment_error or ""))
            self.assertEqual(fresh.availability_status, "unavailable")
            self.assertIsNotNone(fresh.availability_checked_at)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_ba_unavailable_marker_skips_source_snapshot_recovery(self, mock_get):
        mock_get.return_value = _Resp(
            200,
            "<html><body><main><h1>Diese Stelle ist nicht mehr verfuegbar</h1></main></body></html>",
            url="https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-9999999999-S",
        )
        db = self.Session()
        try:
            long_desc = ("Reliable BA source snapshot text for recovery. " * 20).strip()
            job = _insert_job(
                db,
                url="https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-9999999999-S",
                source="ba",
                external_id="10000-9999999999-S",
                description_text=long_desc,
                description_html="<p>" + long_desc + "</p>",
            )
            job.vacancy_full_text = "Existing full text must stay unchanged"
            db.commit()

            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertNotEqual(fresh.enrichment_source, "source_snapshot")
            self.assertIn("vacancy unavailable", (fresh.enrichment_error or ""))
            self.assertEqual(fresh.availability_status, "unavailable")
            self.assertEqual(
                fresh.vacancy_full_text,
                "Existing full text must stay unchanged",
            )
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_ba_empty_shell_page_marks_unavailable(self, mock_get):
        shell_html = (
            "<!doctype html><html lang='de'><head>"
            "<title>Jobsuche der BA</title><base href='/jobsuche/'>"
            "</head><body><jb-root></jb-root></body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            shell_html,
            url="https://www.arbeitsagentur.de/jobsuche/jobdetail/13319-863558/1_599978LS-S",
        )
        db = self.Session()
        try:
            long_desc = ("Reliable BA source snapshot text for recovery. " * 20).strip()
            job = _insert_job(
                db,
                url="https://www.arbeitsagentur.de/jobsuche/jobdetail/13319-863558/1_599978LS-S",
                source="ba",
                external_id="13319-863558/1_599978LS-S",
                description_text=long_desc,
                description_html="<p>" + long_desc + "</p>",
            )
            job.vacancy_full_text = "Existing full text must stay unchanged"
            db.commit()

            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertNotEqual(fresh.enrichment_source, "source_snapshot")
            self.assertIn("vacancy unavailable", (fresh.enrichment_error or ""))
            self.assertEqual(fresh.availability_status, "unavailable")
            self.assertEqual(
                fresh.vacancy_full_text,
                "Existing full text must stay unchanged",
            )
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_stepstone_offline_phrase_marks_unavailable(self, mock_get):
        html = (
            "<html><body>"
            "<h1>This listing went offline.</h1>"
            "<p>Sorry, the listing that you're looking for is expired.</p>"
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.stepstone.de/jobs----13586444-inline.html",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.stepstone.de/jobs----13586444-inline.html",
                source="stepstone_email",
                external_id="ss-offline-1",
                description_text="short source text",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertIn("vacancy unavailable", (fresh.enrichment_error or ""))
            self.assertEqual(fresh.availability_status, "unavailable")
        finally:
            db.close()

    def test_enrich_job_missing_url(self):
        db = self.Session()
        try:
            job = _insert_job(db, url="")
            job.source = "jooble"
            job.external_id = None
            db.commit()
            out = enrich_job_from_url(db, job.id)
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_FAILED)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_FAILED)
            self.assertIn("url is empty", fresh.enrichment_error or "")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_auto_enrich_failed_sets_cooldown_and_blocks_retry_for_24h(self, mock_get):
        mock_get.return_value = _Resp(
            403,
            "<html><body>blocked</body></html>",
            url="https://example.org/job/blocked",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/blocked", source="user_added", external_id="m-blocked")
            out = enrich_job_from_url(db, job.id, is_auto=True)
            self.assertFalse(out.get("ok"))
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(int(fresh.enrichment_auto_fail_count or 0), 1)
            self.assertFalse(is_auto_enrich_allowed(fresh))
            self.assertEqual(auto_enrich_pause_reason(fresh), "cooldown")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_auto_enrich_disables_after_three_days_until_manual_reset(self, mock_get):
        mock_get.return_value = _Resp(
            403,
            "<html><body>blocked</body></html>",
            url="https://example.org/job/blocked-3d",
        )
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/blocked-3d", source="user_added", external_id="m-blocked-3d")
            three_days_ago = utc_now_naive() - timedelta(days=3, minutes=5)
            job.enrichment_auto_fail_count = 2
            job.enrichment_auto_first_failed_at = three_days_ago
            job.enrichment_auto_last_failed_at = three_days_ago
            db.commit()

            out = enrich_job_from_url(db, job.id, is_auto=True)
            self.assertFalse(out.get("ok"))
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertIsNotNone(fresh.enrichment_auto_disabled_at)
            self.assertFalse(is_auto_enrich_allowed(fresh))
            self.assertEqual(auto_enrich_pause_reason(fresh), "disabled")

            changed = reset_auto_enrich_retry_state(fresh)
            self.assertTrue(changed)
            self.assertTrue(is_auto_enrich_allowed(fresh))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_manual_enrich_resets_auto_pause_before_attempt(self, mock_get):
        html = "<html><body><main><h1>Role</h1><p>" + ("Python backend " * 50) + "</p></main></body></html>"
        mock_get.return_value = _Resp(200, html, url="https://example.org/job/manual-reset")
        db = self.Session()
        try:
            job = _insert_job(db, url="https://example.org/job/manual-reset", source="user_added", external_id="m-manual-reset")
            job.enrichment_auto_fail_count = 4
            job.enrichment_auto_first_failed_at = utc_now_naive() - timedelta(days=4)
            job.enrichment_auto_last_failed_at = utc_now_naive() - timedelta(days=1)
            job.enrichment_auto_disabled_at = utc_now_naive() - timedelta(hours=1)
            db.commit()

            out = enrich_job_from_url(db, job.id, reset_auto_state=True)
            self.assertTrue(out.get("ok"))
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(int(fresh.enrichment_auto_fail_count or 0), 0)
            self.assertIsNone(fresh.enrichment_auto_first_failed_at)
            self.assertIsNone(fresh.enrichment_auto_last_failed_at)
            self.assertIsNone(fresh.enrichment_auto_disabled_at)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_ba_uses_source_snapshot_when_page_too_short(self, mock_get):
        mock_get.return_value = _Resp(
            200,
            "<html><body><main><p>short listing text</p></main></body></html>",
            url="https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-1111111111-S",
        )
        db = self.Session()
        try:
            long_desc = ("Backend Entwicklung Java Spring SQL APIs. " * 30).strip()
            job = _insert_job(
                db,
                url="https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-1111111111-S",
                source="ba",
                external_id="10000-1111111111-S",
                description_text=long_desc,
                description_html="<p>" + long_desc + "</p>",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_status, ENRICH_STATUS_OK)
            self.assertEqual(fresh.enrichment_source, "source_snapshot")
            self.assertTrue((fresh.vacancy_full_text or "").startswith("Backend Entwicklung"))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_ba_extracts_detail_beschreibung_container_only(self, mock_get):
        html = (
            "<html><body>"
            '<div id="detail-beschreibung-text-container">'
            "<h6>Ihre Aufgaben</h6>"
            "<p>" + ("Backend Entwicklung mit Java und Spring. " * 20) + "</p>"
            "</div>"
            "<jb-arbeitsorte><h3>Arbeitsorte</h3><p>Karte anzeigen</p></jb-arbeitsorte>"
            "<section id='detail-agdarstellung-container'><p>Unternehmensdarstellung</p></section>"
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-3333333333-S",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-3333333333-S",
                source="ba",
                external_id="10000-3333333333-S",
                description_text="short",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            fresh = db.query(Job).filter(Job.id == job.id).first()
            txt = fresh.vacancy_full_text or ""
            self.assertNotIn("Unternehmensdarstellung", txt)
            self.assertNotIn("Arbeitsorte", txt)
            self.assertNotIn("Karte anzeigen", txt)
            self.assertTrue(txt.startswith("Ihre Aufgaben"))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_arbeitnow_extracts_itemprop_description_only(self, mock_get):
        html = (
            "<html><body>"
            "<main><p>cookie banner and noise</p></main>"
            '<div itemprop="description">'
            "<h2>Role Overview</h2>"
            "<p>" + ("Build backend systems with Python and APIs. " * 20) + "</p>"
            "</div>"
            "<footer><p>legal and privacy text</p></footer>"
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.arbeitnow.com/jobs/companies/acme/fullstack-123",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.arbeitnow.com/jobs/companies/acme/fullstack-123",
                source="arbeitnow",
                external_id="fullstack-123",
                description_text="short source text",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            txt = fresh.vacancy_full_text or ""
            self.assertIn("Role Overview", txt)
            self.assertNotIn("cookie banner and noise", txt)
            self.assertNotIn("legal and privacy text", txt)
            self.assertEqual(fresh.enrichment_source, "http")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_stepstone_uses_full_job_ad_content_container(self, mock_get):
        intro = ("Intro block line for stepstone full extraction. " * 6).strip()
        tasks = ("Task block line for backend engineering and API development. " * 6).strip()
        profile = ("Profile block line with Java Spring SQL and cloud requirements. " * 6).strip()
        benefits = ("Benefits block line with remote work and training options. " * 6).strip()
        html = (
            "<html><body>"
            "<header><p>global site header</p></header>"
            '<div data-atx-component="JobAdContent" data-at="job-ad-content">'
            "<style>.x{color:red}</style>"
            f'<section data-at="section-text-introduction-content"><p>{intro}</p></section>'
            f'<section data-at="section-text-description-content"><p>{tasks}</p></section>'
            f'<section data-at="section-text-profile-content"><p>{profile}</p></section>'
            f'<section data-at="section-text-benefits-content"><p>{benefits}</p></section>'
            "</div>"
            "<footer><p>global footer text</p></footer>"
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.stepstone.de/jobs----13687665-inline.html",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.stepstone.de/jobs----13687665-inline.html",
                source="stepstone_email",
                external_id="ss-1",
                description_text="short digest preview",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            txt = fresh.vacancy_full_text or ""
            self.assertIn("Intro block line", txt)
            self.assertIn("Task block line", txt)
            self.assertIn("Profile block line", txt)
            self.assertIn("Benefits block line", txt)
            self.assertNotIn("global site header", txt)
            self.assertNotIn("global footer text", txt)
            self.assertNotIn(".x{color:red}", txt)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_unknown_source_uses_full_page_body_text(self, mock_get):
        html = (
            "<html><body>"
            "<header><p>global header text</p></header>"
            '<main><p>' + ("Main block text for unknown source. " * 8) + "</p></main>"
            '<section><p>' + ("Second block requirements for unknown source. " * 8) + "</p></section>"
            "<footer><p>global footer text</p></footer>"
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://jobs.external-example.org/vacancy/123",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://jobs.external-example.org/vacancy/123",
                source="user_added",
                external_id="manual-1",
                description_text="short source preview",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            txt = fresh.vacancy_full_text or ""
            self.assertIn("Main block text", txt)
            self.assertIn("Second block requirements", txt)
            self.assertNotIn("global header text", txt)
            self.assertNotIn("global footer text", txt)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_arbeitnow_uses_source_snapshot_when_itemprop_missing(self, mock_get):
        mock_get.return_value = _Resp(
            200,
            "<html><body><main><p>very short text</p></main></body></html>",
            url="https://www.arbeitnow.com/jobs/companies/acme/fullstack-456",
        )
        db = self.Session()
        try:
            long_desc = ("Reliable source description text for arbeitnow. " * 30).strip()
            job = _insert_job(
                db,
                url="https://www.arbeitnow.com/jobs/companies/acme/fullstack-456",
                source="arbeitnow",
                external_id="fullstack-456",
                description_text=long_desc,
                description_html="<p>" + long_desc + "</p>",
            )
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.enrichment_source, "source_snapshot")
            self.assertTrue((fresh.vacancy_full_text or "").startswith("Reliable source description"))
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_kleinanzeigen_uses_itemprop_description_and_h2_company_for_nan(self, mock_get):
        html = (
            "<html><body>"
            "<main><p>noise block that must not be used</p></main>"
            '<p id="viewad-description-text" itemprop="description">'
            "Aufgaben: " + ("Java, Python, SQL, API Entwicklung. " * 20) +
            "</p>"
            '<h2 id="viewad-bizteaser--title"><a href="/pro/hightechfrankfurt">Hightechfrankfurt GbR</a></h2>'
            '<div id="viewad-contact"><div><ul><li><span><span>Ali</span></span></li></ul></div></div>'
            '<span id="viewad-contact-phone"><a href="tel:01764...">01764...</a></span>'
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.kleinanzeigen.de/s-anzeige/example-1",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.kleinanzeigen.de/s-anzeige/example-1",
                source="kleinanzeigen",
                external_id="ka-1",
                description_text="short source text",
            )
            job.company_name = "NaN"
            db.commit()
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.company_name, "Hightechfrankfurt GbR")
            txt = fresh.vacancy_full_text or ""
            self.assertIn("Aufgaben", txt)
            self.assertNotIn("noise block that must not be used", txt)
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_kleinanzeigen_uses_contact_as_company_for_nan(self, mock_get):
        html = (
            "<html><body>"
            '<div itemprop="description"><p>' + ("Backend Support und Entwicklung. " * 20) + "</p></div>"
            '<div id="viewad-contact"><div><ul><li><span><span>Ali</span></span></li></ul></div></div>'
            '<span id="viewad-contact-phone"><a href="tel:01764...">01764...</a></span>'
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.kleinanzeigen.de/s-anzeige/example-2",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.kleinanzeigen.de/s-anzeige/example-2",
                source="kleinanzeigen",
                external_id="ka-2",
                description_text="short source text",
            )
            job.company_name = "NaN"
            db.commit()
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.company_name, "Ali")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_kleinanzeigen_replaces_gesuch_with_contact_person(self, mock_get):
        html = (
            "<html><body>"
            '<div itemprop="description"><p>' + ("Backend Support und Entwicklung. " * 20) + "</p></div>"
            '<div id="viewad-contact"><div><ul><li><span><span>Serat66</span></span></li></ul></div></div>'
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.kleinanzeigen.de/s-anzeige/example-3",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.kleinanzeigen.de/s-anzeige/example-3",
                source="kleinanzeigen",
                external_id="ka-3",
                description_text="short source text",
            )
            job.company_name = "Gesuch"
            db.commit()
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.company_name, "Serat66")
        finally:
            db.close()

    @patch("app.services.vacancy_enrichment.requests.get")
    def test_enrich_kleinanzeigen_always_overwrites_company_name_with_detail_company(self, mock_get):
        html = (
            "<html><body>"
            '<div itemprop="description"><p>' + ("Backend Support und Entwicklung. " * 20) + "</p></div>"
            '<h2 id="viewad-bizteaser--title"><a href="/pro/hightechfrankfurt">Hightechfrankfurt GbR</a></h2>'
            '<div id="viewad-contact"><div><ul><li><span><span>Ali</span></span></li></ul></div></div>'
            "</body></html>"
        )
        mock_get.return_value = _Resp(
            200,
            html,
            url="https://www.kleinanzeigen.de/s-anzeige/example-4",
        )
        db = self.Session()
        try:
            job = _insert_job(
                db,
                url="https://www.kleinanzeigen.de/s-anzeige/example-4",
                source="kleinanzeigen",
                external_id="ka-4",
                description_text="short source text",
            )
            job.company_name = "Old Company Name"
            db.commit()
            out = enrich_job_from_url(db, job.id)
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), ENRICH_STATUS_OK)
            fresh = db.query(Job).filter(Job.id == job.id).first()
            self.assertEqual(fresh.company_name, "Hightechfrankfurt GbR")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
