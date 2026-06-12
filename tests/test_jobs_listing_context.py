import unittest

from werkzeug.datastructures import MultiDict

from app.models import Job, User, UserJob
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.jobs_discovery_feed import sanitize_source_filters
from app.services.jobs_listing_context import build_jobs_listing_context
from app.services.time_utils import utc_now_naive
from tests.db_testkit import build_test_sessionmaker


def _make_job(*, source: str, external_id: str, title: str, is_remote: int = 0) -> Job:
    now = utc_now_naive()
    return Job(
        source=source,
        external_id=external_id,
        fingerprint=f"fp-{source}-{external_id}",
        title=title,
        company_name="ACME",
        country="DE",
        is_remote=int(is_remote),
        score=1.0,
        first_seen_at=now,
        last_seen_at=now,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )


class JobsListingContextTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.db = self.Session()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_sanitize_source_filters_deduplicates_and_filters_unknown(self):
        out = sanitize_source_filters(
            ["ba", "jooble", "arbeitnow"],
            ["ba", "ba", "unknown", "jooble", "jooble"],
        )
        self.assertEqual(out, ["ba", "jooble"])

    def test_build_jobs_listing_context_returns_sanitized_source_filters(self):
        active_user = User(name="Test User", jobcenter_aktenzeichen="X", is_active=1)
        self.db.add(active_user)
        self.db.flush()

        ba_job = _make_job(source="ba", external_id="1", title="Python Engineer", is_remote=1)
        jooble_job = _make_job(source="jooble", external_id="2", title="Java Engineer")
        self.db.add_all([ba_job, jooble_job])
        self.db.flush()

        self.db.add_all(
            [
                UserJob(user_id=active_user.id, job_id=ba_job.id),
                UserJob(user_id=active_user.id, job_id=jooble_job.id),
            ]
        )
        self.db.commit()

        args = MultiDict(
            [
                ("source_mode", "custom"),
                ("source", "ba"),
                ("source", "ba"),
                ("source", "unknown"),
                ("q", "python"),
                ("sort", "score"),
                ("show_online", "1"),
            ]
        )
        ctx = build_jobs_listing_context(
            self.db,
            args,
            inactive_cutoff=utc_now_naive(),
            show_inactive=True,
        )

        self.assertEqual(ctx["source_filters"], ["ba"])
        self.assertTrue(bool(ctx["has_online"]))
        rows = ctx["query"].order_by(Job.id.asc()).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].source, "ba")

    def test_build_jobs_listing_context_handles_missing_active_user_rows(self):
        # Missing active-user rows should not crash the builder.
        self.db.add(_make_job(source="ba", external_id="3", title="DevOps Engineer", is_remote=1))
        self.db.commit()

        ctx = build_jobs_listing_context(
            self.db,
            MultiDict([("source_mode", "custom"), ("source", "ba")]),
            inactive_cutoff=utc_now_naive(),
            show_inactive=True,
        )

        self.assertIn("source_filters", ctx)
        self.assertIn("available_sources", ctx)
        self.assertFalse(bool(ctx["has_online"]))

    def test_user_scoped_exclusion_does_not_hide_same_job_for_other_user(self):
        first_user = User(name="First User", jobcenter_aktenzeichen="A", is_active=1)
        second_user = User(name="Second User", jobcenter_aktenzeichen="B", is_active=0)
        self.db.add_all([first_user, second_user])
        self.db.flush()

        job = _make_job(source="ba", external_id="shared", title="SAP Administrator")
        self.db.add(job)
        self.db.flush()
        self.db.add_all(
            [
                UserJob(user_id=first_user.id, job_id=job.id, score=1.0, is_excluded=1),
                UserJob(user_id=second_user.id, job_id=job.id, score=99.0, is_excluded=0),
            ]
        )
        self.db.commit()

        first_ctx = build_jobs_listing_context(
            self.db,
            MultiDict(),
            inactive_cutoff=utc_now_naive(),
            show_inactive=True,
        )
        self.assertEqual([], first_ctx["query"].all())

        token = set_current_ingest_user_id(second_user.id)
        try:
            second_ctx = build_jobs_listing_context(
                self.db,
                MultiDict(),
                inactive_cutoff=utc_now_naive(),
                show_inactive=True,
            )
            rows = second_ctx["query"].all()
        finally:
            reset_current_ingest_user_id(token)

        self.assertEqual([job.id], [row.id for row in rows])


if __name__ == "__main__":
    unittest.main()
