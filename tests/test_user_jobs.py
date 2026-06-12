import unittest

from app.models import Job, User, UserJob
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.user_jobs import assign_job_to_user
from tests.db_testkit import build_test_sessionmaker


def _insert_job(db, *, title: str = "Backend Engineer") -> Job:
    now = utc_now_naive()
    job = Job(
        source="ba",
        external_id=f"ext-{title.lower().replace(' ', '-')}",
        fingerprint=make_fingerprint("ACME", title),
        title=title,
        company_name="ACME",
        company_city="Berlin",
        location_text="Berlin",
        country="DE",
        is_remote=0,
        url="https://example.org/job",
        description_text="Python backend",
        language_guess="de",
        seniority_guess="mid",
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


class UserJobsTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_assign_job_to_user_requires_existing_user_and_job(self):
        db = self.Session()
        try:
            user = User(name="Owner", jobcenter_aktenzeichen="1000", is_active=1)
            db.add(user)
            db.commit()
            db.refresh(user)
            job = _insert_job(db)

            self.assertFalse(assign_job_to_user(db, user_id=user.id, job_id=999999))
            self.assertFalse(assign_job_to_user(db, user_id=999999, job_id=job.id))
            self.assertEqual(db.query(UserJob).count(), 0)

            self.assertTrue(assign_job_to_user(db, user_id=user.id, job_id=job.id))
            db.commit()
            self.assertEqual(db.query(UserJob).count(), 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
