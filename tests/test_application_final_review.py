import unittest

from app.main import app
from app.models import Application, ApplicationDraft, ApplicationPipeline, CandidateDocument, Job, JobContact, UserJob
from app.services.application_final_review import build_final_review_payload, collect_final_review_confirm_form
from app.services.gmail_drafts import build_gmail_draft_payload, normalize_recipient_email
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.user_context import SESSION_ACTIVE_USER_KEY
import app.web.routes.applications_final_review as final_review_routes
import app.web.routes.jobs as jobs_routes
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile
from tests.frontend_contract_helpers import ROOT


def _insert_job(db, *, title: str = "Backend Engineer") -> Job:
    now = utc_now_naive()
    job = Job(
        source="stepstone",
        external_id=f"final-review-{title}",
        fingerprint=make_fingerprint("Review GmbH", title),
        title=title,
        company_name="Review GmbH",
        company_city="Berlin",
        company_site="https://review.example/careers",
        location_text="Berlin",
        country="DE",
        is_remote=0,
        url="https://stepstone.example/job",
        description_text="Bitte senden Sie einen Lebenslauf und ein Anschreiben.",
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


class ApplicationFinalReviewTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self.original_final_session = final_review_routes.SessionLocal
        self.original_jobs_session = jobs_routes.SessionLocal
        final_review_routes.SessionLocal = self.Session
        jobs_routes.SessionLocal = self.Session
        self.ingest_tokens = []
        db = self.Session()
        try:
            user, profile = create_test_user_profile(db, full_name="Review User", email="review@example.com")
            self.user_id = int(user.id)
            self.ingest_tokens.append(set_current_ingest_user_id(self.user_id))
            self.profile_id = int(profile.id)
        finally:
            db.close()
        with self.client.session_transaction() as session:
            session[SESSION_ACTIVE_USER_KEY] = self.user_id

    def tearDown(self):
        while self.ingest_tokens:
            reset_current_ingest_user_id(self.ingest_tokens.pop())
        final_review_routes.SessionLocal = self.original_final_session
        jobs_routes.SessionLocal = self.original_jobs_session
        self.engine.dispose()

    def test_final_review_confirm_form_collector_normalizes_payload(self):
        payload = collect_final_review_confirm_form(
            {
                "contact_name": "Maria Schmidt",
                "contact_email": "maria@example.org",
                "contact_phone": "+49 30",
                "apply_channel": "gmail_draft",
                "apply_channel_detail": "maria@example.org",
                "user_note": "sent",
                "confirm_checked_text": "1",
                "confirm_checked_documents": "1",
                "confirm_sent": "1",
            }
        )
        self.assertEqual(payload["contact_name"], "Maria Schmidt")
        self.assertTrue(payload["confirm_checked_text"])
        self.assertTrue(payload["confirm_checked_documents"])
        self.assertTrue(payload["confirm_sent"])
        self.assertFalse(payload["confirm_ignore_warnings"])

    def _reviewed_job(self) -> int:
        db = self.Session()
        try:
            job = _insert_job(db)
            db.add(UserJob(user_id=self.user_id, job_id=int(job.id), score=0.0, is_excluded=0))
            db.add(ApplicationPipeline(job_id=int(job.id), user_id=self.user_id, status="reviewed", created_by="test"))
            db.add(
                ApplicationDraft(
                    job_id=int(job.id),
                    user_id=self.user_id,
                    resume_text="Lebenslauf vorhanden",
                    letter_text="Sehr geehrte Damen und Herren,\n\nAnschreiben voller Text.\n\nMit freundlichen GrГјГџen",
                    last_reviewed_at=utc_now_naive(),
                )
            )
            db.commit()
            return int(job.id)
        finally:
            db.close()

    def test_final_review_page_shows_apply_kit_and_contact(self):
        job_id = self._reviewed_job()
        db = self.Session()
        try:
            db.add(JobContact(job_id=job_id, user_id=self.user_id, name="Maria", email="maria@example.org"))
            db.commit()
        finally:
            db.close()

        resp = self.client.get(f"/applications/final-review/{job_id}")

        self.assertEqual(200, resp.status_code)
        html = resp.get_data(as_text=True)
        self.assertIn("Bewerbung vorbereiten", html)
        self.assertIn("maria@example.org", html)
        self.assertIn(f"/applications/drafts/{job_id}/export.pdf?section=resume&amp;style=ats", html)
        self.assertIn("Скопировать Anschreiben", html)

        self.assertIn("Gmail draft payload is ready", html)
        self.assertIn("Attachments: 2", html)
        self.assertIn('option value="gmail_draft" selected', html)
        self.assertLess(html.find("dom_helpers.js"), html.find("applications_final_review.js"))
        final_review_js = (ROOT / "app/web/static/applications_final_review.js").read_text(encoding="utf-8")
        self.assertIn("Missing JobhuntDom helpers", final_review_js)
        self.assertNotIn("navigator.clipboard.writeText", final_review_js)
        self.assertNotIn("document.execCommand", final_review_js)

    def test_final_review_omits_unsafe_external_channel_links(self):
        job_id = self._reviewed_job()
        db = self.Session()
        try:
            job = db.query(Job).filter(Job.id == job_id).one()
            job.url = "javascript:alert(1)"
            job.company_site = "http://127.0.0.1:5000/admin"
            db.commit()
        finally:
            db.close()

        resp = self.client.get(f"/applications/final-review/{job_id}")

        self.assertEqual(200, resp.status_code)
        html = resp.get_data(as_text=True)
        self.assertNotIn("javascript:alert", html)
        self.assertNotIn("127.0.0.1:5000", html)

    def test_gmail_draft_payload_is_prepared_without_sending(self):
        job_id = self._reviewed_job()
        db = self.Session()
        try:
            db.add(JobContact(job_id=job_id, user_id=self.user_id, name="Maria", email="Maria.Schmidt@Example.ORG"))
            cert = CandidateDocument(
                profile_id=self.profile_id,
                doc_type="certificate",
                original_name="certificate.pdf",
                stored_name="certificate.pdf",
                size_bytes=1024,
            )
            db.add(cert)
            db.commit()
            db.refresh(cert)
            cert_url = f"/profile/documents/{int(cert.id)}/open"

            payload = build_final_review_payload(db, job_id=job_id)
        finally:
            db.close()

        gmail = payload.get("gmail_draft") or {}
        self.assertTrue(gmail.get("ok"))
        self.assertEqual("gmail", gmail.get("provider"))
        self.assertEqual("draft_only", gmail.get("send_mode"))
        self.assertEqual("maria.schmidt@example.org", gmail.get("recipient"))
        self.assertEqual("gmail_draft", payload.get("default_channel"))
        self.assertEqual("gmail_draft", (payload.get("channels") or [{}])[0].get("key"))
        self.assertIn("Bewerbung als", gmail.get("subject"))
        self.assertIn("Anschreiben voller Text", gmail.get("body_text"))
        self.assertEqual(
            ["cv", "cover_letter", "certificate"],
            [row.get("doc_type") for row in gmail.get("attachments") or []],
        )
        self.assertEqual(cert_url, (gmail.get("attachments") or [])[-1].get("url"))

    def test_gmail_draft_payload_blocks_missing_recipient(self):
        job_id = self._reviewed_job()
        db = self.Session()
        try:
            payload = build_final_review_payload(db, job_id=job_id)
        finally:
            db.close()

        gmail = build_gmail_draft_payload(payload)

        self.assertFalse(gmail.get("ok"))
        self.assertIn("recipient_missing", gmail.get("blocks") or [])

    def test_gmail_draft_recipient_rejects_display_name(self):
        self.assertEqual("", normalize_recipient_email("Maria <maria@example.org>"))

    def test_confirm_final_review_updates_user_scoped_contact_and_marks_applied(self):
        job_id = self._reviewed_job()

        resp = self.client.post(
            f"/applications/final-review/{job_id}/confirm",
            data={
                "contact_name": "Maria Schmidt",
                "contact_email": "Maria.Schmidt@Example.ORG",
                "contact_phone": "+49 30 123",
                "apply_channel": "email",
                "apply_channel_detail": "maria.schmidt@example.org",
                "user_note": "Sent by email from final review",
                "confirm_checked_text": "1",
                "confirm_checked_documents": "1",
                "confirm_ignore_warnings": "1",
                "confirm_sent": "1",
            },
        )

        self.assertEqual(302, resp.status_code)
        db = self.Session()
        try:
            contact = db.query(JobContact).filter(JobContact.job_id == job_id, JobContact.user_id == self.user_id).one()
            self.assertEqual("Maria Schmidt", contact.name)
            self.assertEqual("maria.schmidt@example.org", contact.email)
            app_row = db.query(Application).filter(Application.job_id == job_id, Application.user_id == self.user_id).one()
            self.assertEqual("email", app_row.apply_channel)
            self.assertEqual("maria.schmidt@example.org", app_row.apply_channel_detail)
            self.assertEqual("Maria Schmidt", app_row.ansprechpartner_name)
            self.assertIn("+49 30 123", app_row.ansprechpartner_kontakt)
            pipeline = (
                db.query(ApplicationPipeline)
                .filter(ApplicationPipeline.job_id == job_id, ApplicationPipeline.user_id == self.user_id)
                .one()
            )
            self.assertEqual("applied", pipeline.status)
        finally:
            db.close()

    def test_confirm_final_review_normalizes_gmail_draft_detail_from_contact(self):
        job_id = self._reviewed_job()

        resp = self.client.post(
            f"/applications/final-review/{job_id}/confirm",
            data={
                "contact_name": "Maria Schmidt",
                "contact_email": "Maria.Schmidt@Example.ORG",
                "contact_phone": "",
                "apply_channel": "gmail_draft",
                "apply_channel_detail": "Maria <maria@example.org>",
                "confirm_checked_text": "1",
                "confirm_checked_documents": "1",
                "confirm_ignore_warnings": "1",
                "confirm_sent": "1",
            },
        )

        self.assertEqual(302, resp.status_code)
        db = self.Session()
        try:
            app_row = db.query(Application).filter(Application.job_id == job_id, Application.user_id == self.user_id).one()
            self.assertEqual("gmail_draft", app_row.apply_channel)
            self.assertEqual("maria.schmidt@example.org", app_row.apply_channel_detail)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
