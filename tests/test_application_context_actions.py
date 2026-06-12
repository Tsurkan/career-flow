import unittest

from app.models import Application, Job, JobAction, User, UserJob
from app.services.application_context import (
    add_action_if_missing,
    ensure_applications_for_applied,
    get_deleted_job_ids,
    has_action,
    is_deleted,
    remove_actions,
)
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user
from tests.db_testkit import build_test_sessionmaker


def _active_user_id(db) -> int:
    return int(get_active_user(db).id)


def _assign_job(db, *, user_id: int, job_id: int) -> None:
    db.add(UserJob(user_id=int(user_id), job_id=int(job_id), score=10.0, is_excluded=0))
    db.commit()


def _insert_job(db, *, title: str = "Backend Engineer", source: str = "ba", assign: bool = True) -> Job:
    now = utc_now_naive()
    company = f"ACME {source}"
    city = "Berlin"
    fp = make_fingerprint(company, title)
    row = Job(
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
    db.add(row)
    db.commit()
    db.refresh(row)
    if assign:
        _assign_job(db, user_id=_active_user_id(db), job_id=int(row.id))
    return row


class ApplicationContextActionsTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_add_action_if_missing_is_idempotent(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            first = add_action_if_missing(
                db,
                job_id=job.id,
                action_type="applied",
                payload_json='{"source":"test"}',
            )
            second = add_action_if_missing(
                db,
                job_id=job.id,
                action_type="applied",
            )
            db.commit()

            self.assertTrue(first)
            self.assertFalse(second)
            self.assertTrue(has_action(db, job.id, "applied"))
            rows = (
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "applied")
                .all()
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].payload_json, '{"source":"test"}')
        finally:
            db.close()

    def test_remove_actions_deletes_matching_rows_only(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            user_id = int(get_active_user(db).id)
            db.add(JobAction(job_id=job.id, user_id=user_id, action_type="hidden"))
            db.add(JobAction(job_id=job.id, user_id=user_id, action_type="hidden"))
            db.add(JobAction(job_id=job.id, user_id=user_id, action_type="applied"))
            db.commit()

            removed = remove_actions(
                db,
                job_id=job.id,
                action_type="hidden",
            )
            db.commit()

            self.assertEqual(removed, 2)
            hidden_left = (
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "hidden")
                .count()
            )
            applied_left = (
                db.query(JobAction)
                .filter(JobAction.job_id == job.id, JobAction.action_type == "applied")
                .count()
            )
            self.assertEqual(hidden_left, 0)
            self.assertEqual(applied_left, 1)
        finally:
            db.close()

    def test_add_action_if_missing_rejects_missing_job(self):
        db = self.Session()
        try:
            created = add_action_if_missing(
                db,
                job_id=999999,
                action_type="hidden",
            )
            db.commit()

            self.assertFalse(created)
            self.assertEqual(db.query(JobAction).count(), 0)
        finally:
            db.close()

    def test_add_action_if_missing_rejects_unassigned_job(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Unassigned Action Target", assign=False)
            created = add_action_if_missing(
                db,
                job_id=job.id,
                action_type="hidden",
            )
            db.commit()

            self.assertFalse(created)
            self.assertFalse(has_action(db, job.id, "hidden"))
            self.assertEqual(db.query(UserJob).filter(UserJob.job_id == job.id).count(), 0)
        finally:
            db.close()

    def test_is_deleted_and_get_deleted_job_ids_track_tombstones(self):
        db = self.Session()
        try:
            job_a = _insert_job(db, title="Deleted Tombstone A")
            job_b = _insert_job(db, title="Deleted Tombstone B")
            add_action_if_missing(db, job_id=job_a.id, action_type="deleted")
            add_action_if_missing(db, job_id=job_a.id, action_type="deleted")
            add_action_if_missing(db, job_id=job_b.id, action_type="hidden")
            db.commit()

            self.assertTrue(is_deleted(db, job_a.id))
            self.assertFalse(is_deleted(db, job_b.id))
            self.assertEqual(get_deleted_job_ids(db), {job_a.id})
        finally:
            db.close()

    def test_action_helpers_ignore_unscoped_legacy_actions(self):
        db = self.Session()
        try:
            active_user = User(name="Action Active", jobcenter_aktenzeichen="action", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            import app.services.application_context as application_context_service

            original_active_user_id = application_context_service.get_active_user_id
            application_context_service.get_active_user_id = lambda _db: int(active_user.id)
            try:
                job = _insert_job(db, title="Legacy Action Ignored", assign=False)
                _assign_job(db, user_id=int(active_user.id), job_id=int(job.id))
                db.add(JobAction(job_id=job.id, user_id=None, action_type="deleted"))
                db.commit()

                self.assertFalse(is_deleted(db, job.id))
                self.assertEqual(get_deleted_job_ids(db), set())
                self.assertFalse(has_action(db, job.id, "deleted"))

                removed = remove_actions(db, job_id=job.id, action_type="deleted")
                db.commit()
                self.assertEqual(0, removed)
                self.assertEqual(
                    1,
                    db.query(JobAction)
                    .filter(JobAction.job_id == job.id, JobAction.action_type == "deleted")
                    .count(),
                )
            finally:
                application_context_service.get_active_user_id = original_active_user_id
        finally:
            db.close()

    def test_ensure_applications_for_applied_skips_unassigned_stale_actions(self):
        db = self.Session()
        try:
            assigned_job = _insert_job(db, title="Assigned Applied Sync", assign=True)
            stale_job = _insert_job(db, title="Stale Applied Sync", assign=False)
            user_id = _active_user_id(db)
            db.add(JobAction(job_id=assigned_job.id, user_id=user_id, action_type="applied"))
            db.add(JobAction(job_id=stale_job.id, user_id=user_id, action_type="applied"))
            db.commit()

            created = ensure_applications_for_applied(db)

            self.assertEqual(created, 1)
            rows = db.query(Application).filter(Application.user_id == user_id).all()
            self.assertEqual([assigned_job.id], [row.job_id for row in rows])
            self.assertEqual("Assigned Applied Sync", rows[0].stellenbeschreibung_title)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
