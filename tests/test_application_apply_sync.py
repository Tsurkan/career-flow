import unittest

from app.models import Application, ApplicationPipeline, Job, JobAction, UserJob
from app.services.application_pipeline import sync_applied_to_jobcenter
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user
from tests.db_testkit import build_test_sessionmaker


def _insert_job(db, *, title: str = "Backend Engineer", company: str = "ACME", assign: bool = True) -> Job:
    now = utc_now_naive()
    city = "Berlin"
    fp = make_fingerprint(company, title)
    job = Job(
        source="ba",
        external_id=f"ext-{title.lower().replace(' ', '-')}",
        fingerprint=fp,
        title=title,
        company_name=company,
        company_city=city,
        company_site=None,
        location_text=city,
        country="DE",
        is_remote=0,
        distance_km=None,
        url=f"https://example.org/{title.lower().replace(' ', '-')}",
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
    if assign:
        user_id = int(get_active_user(db).id)
        db.add(UserJob(user_id=user_id, job_id=int(job.id), score=10.0, is_excluded=0))
        db.commit()
    return job


class ApplicationApplySyncTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_sync_creates_application_and_applied_action(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(db)
            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=False)
            db.commit()

            app_row = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            action = (
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "applied")
                .first()
            )
            self.assertIsNotNone(app_row)
            self.assertIsNotNone(action)
        finally:
            db.close()

    def test_sync_respects_refresh_existing_flag(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(db, title="Initial title", company="Initial GmbH")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=user_id,
                    unternehmen_name="Old Name",
                    unternehmen_city="Old City",
                    stellenbeschreibung_title="Old Title",
                    art_der_bewerbung=4,
                    quelle="old_source",
                    link="https://old.example.org",
                    notiz="old note",
                )
            )
            db.commit()

            job.company_name = "New GmbH"
            job.company_city = "Munich"
            job.title = "New title"
            job.source = "jooble"
            job.url = "https://new.example.org"
            db.commit()

            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=False)
            db.commit()
            stale = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            self.assertEqual(stale.unternehmen_name, "Old Name")
            self.assertEqual(stale.link, "https://old.example.org")

            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=True)
            db.commit()
            fresh = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            self.assertEqual(fresh.unternehmen_name, "New GmbH")
            self.assertEqual(fresh.unternehmen_city, "Munich")
            self.assertEqual(fresh.stellenbeschreibung_title, "New title")
            self.assertEqual(fresh.quelle, "jooble")
            self.assertEqual(fresh.link, "https://new.example.org")
        finally:
            db.close()

    def test_sync_stores_safe_application_link(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(db, title="Unsafe Apply Link")
            job.url = "javascript:alert(1)"
            db.commit()

            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=False)
            db.commit()

            app_row = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            self.assertIsNotNone(app_row)
            self.assertEqual("", app_row.link)
        finally:
            db.close()

    def test_sync_ignores_unscoped_legacy_application(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(db, title="Legacy ignored", company="Current GmbH")
            db.add(
                Application(
                    job_id=job.id,
                    user_id=None,
                    unternehmen_name="Legacy Name",
                    unternehmen_city="Legacy City",
                    stellenbeschreibung_title="Legacy Title",
                    art_der_bewerbung=4,
                    quelle="legacy",
                    link="https://legacy.example.org",
                )
            )
            db.commit()

            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=True)
            db.commit()

            active_row = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            legacy_row = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id.is_(None))
                .first()
            )
            self.assertIsNotNone(active_row)
            self.assertIsNotNone(legacy_row)
            self.assertEqual("Current GmbH", active_row.unternehmen_name)
            self.assertEqual("Legacy Name", legacy_row.unternehmen_name)
        finally:
            db.close()

    def test_sync_copies_internal_channel_metadata_without_changing_jobcenter_type(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(db)
            job.source = "stepstone"
            db.commit()
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=user_id,
                    status="apply_in_progress",
                    apply_channel="source_portal",
                    apply_channel_detail="stepstone",
                    user_note="sent through portal profile",
                )
            )
            db.commit()

            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=False)
            db.commit()

            app_row = (
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            self.assertIsNotNone(app_row)
            self.assertEqual(app_row.art_der_bewerbung, 4)
            self.assertEqual(app_row.apply_channel, "source_portal")
            self.assertEqual(app_row.apply_channel_detail, "stepstone")
            self.assertEqual(app_row.user_note, "sent through portal profile")
        finally:
            db.close()

    def test_sync_rejects_unassigned_job(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(db, title="Unassigned apply sync", assign=False)

            sync_applied_to_jobcenter(db, job_id=job.id, refresh_existing=True)
            db.commit()

            self.assertIsNone(
                db.query(Application)
                .filter(Application.job_id == job.id, Application.user_id == user_id)
                .first()
            )
            self.assertIsNone(
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "applied")
                .first()
            )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
