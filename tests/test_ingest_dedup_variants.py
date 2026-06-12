import unittest
from datetime import datetime, timedelta

from werkzeug.datastructures import MultiDict

from app.db import SessionLocal, init_db
from app.models import (
    User,
    UserJob,
    Job,
    JobAction,
    JobSource,
    JobTombstone,
    JobVariant,
    ProcessedMessage,
    Proof,
    SourceRun,
)
from app.services.job_detail_view import collect_related_city_variants
from app.services.jobs_discovery_feed import build_jobs_feed_page
from app.services.jobs_workspace_views import (
    build_jobs_base_query,
    jobs_filter_state_from_request_args,
    jobs_search_terms,
    normalize_jobs_search_text,
    parse_page_from_args,
)
from app.services.scoring import get_runtime_filter_terms, set_runtime_filter_terms
from app.services.time_utils import utc_now_naive
from app.services.ingest_gmail import (
    load_processed_message,
    mark_processed_message,
    upsert_gmail_job,
)
from app.services.ingest_primitives import utcnow_naive
from app.services.ingest_upsert import (
    UPSERT_SUPPRESSED,
    UPSERT_UPDATED,
    build_fingerprint,
    create_job_from_normalized,
    find_existing_job,
    is_job_tombstoned,
    recover_after_integrity_conflict,
    upsert_job_relations,
)
from app.services.job_retention import cleanup_unused_jobs


class IngestDedupVariantsTest(unittest.TestCase):
    @classmethod
    def setUpClass(_cls):
        init_db()

    def setUp(self):
        self.db = SessionLocal()
        self.db.query(ProcessedMessage).delete()
        self.db.query(Proof).delete()
        self.db.query(UserJob).delete()
        self.db.query(User).delete()
        self.db.query(JobVariant).delete()
        self.db.query(JobSource).delete()
        self.db.query(JobAction).delete()
        self.db.query(JobTombstone).delete()
        self.db.query(SourceRun).delete()
        self.db.query(Job).delete()
        self.db.add(User(id=1, name="Test User", jobcenter_aktenzeichen="1004", is_active=1))
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def _base_data(self, city: str, url: str, ext_id: str):
        return {
            "source": "stepstone_email",
            "external_id": ext_id,
            "title": "Senior Python Developer",
            "company_name": "ACME GmbH",
            "company_city": city,
            "location_text": city,
            "country": "DE",
            "is_remote": 0,
            "url": url,
            "description_text": "desc",
            "description_html": "<p>desc</p>",
            "salary_text": "50k",
            "source_meta": {"test": "1"},
            "language_guess": "en",
            "seniority_guess": "senior",
            "employment_type_guess": "fulltime",
            "tags_json": None,
            "score": 1.0,
            "published_at": None,
            "is_excluded": 0,
            "is_recruiter_guess": 0,
            "is_zeitarbeit_guess": 0,
            "is_pav_guess": 0,
        }

    def _assign_job(self, job: Job, *, score: float = 1.0, is_excluded: int = 0) -> None:
        self.db.add(
            UserJob(
                user_id=1,
                job_id=int(job.id),
                score=float(score),
                is_excluded=int(is_excluded),
            )
        )

    def _jobs_feed_query(self):
        return build_jobs_base_query(
            self.db,
            user_id=1,
            search_text="",
            show_excluded=True,
            source_filters=[],
            source_filters_all=True,
            show_hidden=True,
            show_inactive=True,
            show_online=True,
            inactive_cutoff=datetime(2000, 1, 1),
        )

    def test_dedup_ignores_city_and_tracks_variants(self):
        now = utcnow_naive()
        d1 = self._base_data("Frankfurt", "https://example.org/jobs/1", "ext-1")
        fp1 = build_fingerprint(d1)
        job = create_job_from_normalized(d1, fp=fp1, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        upsert_job_relations(self.db, job_id=job.id, data=d1)

        d2 = self._base_data("Berlin", "https://example.org/jobs/2", "ext-2")
        fp2 = build_fingerprint(d2)
        self.assertEqual(fp1, fp2)
        found = find_existing_job(self.db, d2, fp=fp2)
        self.assertIsNotNone(found)
        self.assertEqual(found.id, job.id)
        upsert_job_relations(self.db, job_id=found.id, data=d2)
        self.db.commit()

        variants = (
            self.db.query(JobVariant)
            .filter(JobVariant.job_id == job.id)
            .order_by(JobVariant.city.asc())
            .all()
        )
        self.assertEqual(len(variants), 2)
        self.assertEqual([v.city for v in variants], ["Berlin", "Frankfurt"])

    def test_jobs_feed_lists_related_variant_cities(self):
        now = utcnow_naive()
        d1 = self._base_data("Frankfurt", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(d1)
        job = create_job_from_normalized(d1, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        self._assign_job(job)
        upsert_job_relations(self.db, job_id=job.id, data=d1)

        d2 = self._base_data("Berlin", "https://example.org/jobs/2", "ext-2")
        upsert_job_relations(self.db, job_id=job.id, data=d2)
        self.db.commit()

        payload = build_jobs_feed_page(
            self.db,
            q=self._jobs_feed_query(),
            inactive_cutoff=datetime(2000, 1, 1),
            page=1,
            page_size=20,
            sort_by="score",
        )

        self.assertEqual(payload["items"][0]["city"], "Berlin; Frankfurt")

    def test_jobs_page_args_default_invalid_page_to_first_page(self):
        args = MultiDict([("page", "not-a-number"), ("source", "ba")])

        self.assertEqual(1, parse_page_from_args(args))
        self.assertEqual(1, jobs_filter_state_from_request_args(args)["page"])

    def test_jobs_base_query_searches_title_and_company(self):
        now = utcnow_naive()
        d1 = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        d1["title"] = "Senior Python Developer"
        d1["company_name"] = "ACME GmbH"
        job1 = create_job_from_normalized(d1, fp=build_fingerprint(d1), now=now, score=1.0)
        d2 = self._base_data("Berlin", "https://example.org/jobs/2", "ext-2")
        d2["title"] = "Office Manager"
        d2["company_name"] = "Beta GmbH"
        job2 = create_job_from_normalized(d2, fp=build_fingerprint(d2), now=now, score=1.0)
        self.db.add_all([job1, job2])
        self.db.flush()
        self.db.add_all(
            [
                UserJob(user_id=1, job_id=job1.id),
                UserJob(user_id=1, job_id=job2.id),
            ]
        )
        self.db.commit()

        q = build_jobs_base_query(
            self.db,
            user_id=1,
            search_text="python acme",
            show_excluded=True,
            source_filters=[],
            source_filters_all=True,
            show_hidden=True,
            show_inactive=True,
            show_online=True,
            inactive_cutoff=datetime(2000, 1, 1),
        )

        self.assertEqual([row.id for row in q.order_by(Job.id.asc()).all()], [job1.id])

        q = build_jobs_base_query(
            self.db,
            user_id=1,
            search_text="beta",
            show_excluded=True,
            source_filters=[],
            source_filters_all=True,
            show_hidden=True,
            show_inactive=True,
            show_online=True,
            inactive_cutoff=datetime(2000, 1, 1),
        )

        self.assertEqual([row.id for row in q.order_by(Job.id.asc()).all()], [job2.id])

    def test_jobs_search_text_is_limited(self):
        raw = "  " + " ".join(f"term{i}" for i in range(20)) + " " + ("x" * 200)
        normalized = normalize_jobs_search_text(raw)

        self.assertLessEqual(len(normalized), 120)
        self.assertEqual(len(jobs_search_terms(raw)), 8)

    def test_jobs_feed_marks_new_until_next_source_run(self):
        now = utcnow_naive()
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        job = create_job_from_normalized(data, fp=build_fingerprint(data), now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        self._assign_job(job)
        self.db.add(
            SourceRun(
                source="stepstone_email",
                last_run_at=now - timedelta(minutes=1),
                last_success_at=now - timedelta(minutes=1),
            )
        )
        self.db.commit()

        payload = build_jobs_feed_page(
            self.db,
            q=self._jobs_feed_query(),
            inactive_cutoff=datetime(2000, 1, 1),
            page=1,
            page_size=20,
            sort_by="score",
        )

        self.assertTrue(payload["items"][0]["is_new"])

        source_run = self.db.query(SourceRun).filter(SourceRun.source == "stepstone_email").one()
        source_run.last_run_at = now + timedelta(minutes=1)
        self.db.commit()

        payload = build_jobs_feed_page(
            self.db,
            q=self._jobs_feed_query(),
            inactive_cutoff=datetime(2000, 1, 1),
            page=1,
            page_size=20,
            sort_by="score",
        )

        self.assertFalse(payload["items"][0]["is_new"])

    def test_jobs_feed_lists_all_exclusion_reasons(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(exclude_terms=["sap"], exclude_partial_terms=["pflege"])
            now = utcnow_naive()
            data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
            data["title"] = "SAP Pflegehelfer"
            data["is_excluded"] = 1
            job = create_job_from_normalized(data, fp=build_fingerprint(data), now=now, score=1.0)
            self.db.add(job)
            self.db.flush()
            self._assign_job(job, is_excluded=1)
            self.db.commit()

            payload = build_jobs_feed_page(
                self.db,
                q=self._jobs_feed_query(),
                inactive_cutoff=datetime(2000, 1, 1),
                page=1,
                page_size=20,
                sort_by="score",
            )

            self.assertEqual(payload["items"][0]["exclude_reasons"], ["sap", "pflege"])
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )

    def test_ingest_update_respects_full_text_for_exclusion_like_rescore(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(exclude_terms=["sap"], exclude_partial_terms=[])
            now = utcnow_naive()
            data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
            data["title"] = "Backend Engineer"
            data["description_text"] = "Python APIs"
            job = create_job_from_normalized(data, fp=build_fingerprint(data), now=now, score=0.0)
            job.vacancy_full_text = "Python backend services and REST APIs"
            job.is_excluded = 0
            self.db.add(job)
            self.db.commit()

            update = dict(data)
            update["description_text"] = "SAP ABAP snippet from source"
            update["is_excluded"] = 1

            updated_job, status = upsert_gmail_job(self.db, update)
            self.assertIsNotNone(updated_job)
            self.assertEqual(status, UPSERT_UPDATED)
            self.assertEqual(int(updated_job.is_excluded or 0), 0)
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )

    def test_job_detail_related_cities_include_clickable_variant_url(self):
        now = utcnow_naive()
        d1 = self._base_data("Frankfurt", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(d1)
        job = create_job_from_normalized(d1, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        upsert_job_relations(self.db, job_id=job.id, data=d1)

        d2 = self._base_data("Berlin", "https://example.org/jobs/2", "ext-2")
        upsert_job_relations(self.db, job_id=job.id, data=d2)
        self.db.commit()

        related = collect_related_city_variants(self.db, job)

        self.assertEqual([row["city"] for row in related], ["Berlin", "Frankfurt"])
        self.assertEqual(related[0]["source"], "stepstone_email")
        self.assertEqual(related[0]["url"], "https://example.org/jobs/2")

    def test_processed_message_registry(self):
        mark_processed_message(
            self.db,
            user_id=1,
            gmail_message_id="msg-1",
            gmail_thread_id="thread-1",
            provider="stepstone_email",
            label="jobhunt_ingest",
            internal_unix=1700000000,
            status="ok",
            error_text=None,
            jobs_created=2,
            jobs_updated=1,
            variants_upserted=3,
        )
        self.db.commit()

        row = load_processed_message(self.db, user_id=1, gmail_message_id="msg-1")
        self.assertIsNotNone(row)
        self.assertEqual(row.provider, "stepstone_email")
        self.assertEqual(row.jobs_created, 2)
        self.assertEqual(row.variants_upserted, 3)

    def test_recover_after_integrity_conflict_suppresses_deleted_job_without_updates(self):
        now = utcnow_naive()
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        original_last_seen = job.last_seen_at
        self.db.add(UserJob(user_id=1, job_id=job.id))
        self.db.add(JobAction(job_id=job.id, user_id=1, action_type="deleted", action_at=utc_now_naive()))
        self.db.commit()

        changed = dict(data)
        changed["description_text"] = "new description"
        changed["published_at"] = utcnow_naive()
        status = recover_after_integrity_conflict(
            self.db,
            changed,
            now=utcnow_naive(),
        )
        self.db.commit()

        self.assertEqual(status, UPSERT_SUPPRESSED)
        fresh = self.db.query(Job).filter(Job.id == job.id).first()
        self.assertIsNotNone(fresh)
        self.assertEqual(fresh.description_text, "desc")
        self.assertEqual(fresh.last_seen_at, original_last_seen)

    def test_cleanup_deleted_unused_job_leaves_tombstone(self):
        now = utcnow_naive() - timedelta(days=30)
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        job_id = job.id
        self.db.add(JobAction(job_id=job.id, action_type="deleted", action_at=now))
        self.db.commit()

        result = cleanup_unused_jobs(limit=10)

        self.assertEqual(result["deleted"], 1)
        self.assertEqual(self.db.query(Job).filter(Job.id == job_id).count(), 0)
        tombstone = self.db.query(JobTombstone).filter(JobTombstone.fingerprint == fp).first()
        self.assertIsNotNone(tombstone)
        self.assertTrue(is_job_tombstoned(self.db, data, fp=fp))

    def test_cleanup_hidden_unused_job_removes_user_assignment_without_tombstone(self):
        now = utcnow_naive() - timedelta(days=90)
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        job_id = int(job.id)
        self.db.add(UserJob(user_id=1, job_id=job_id))
        self.db.add(JobAction(job_id=job_id, user_id=1, action_type="hidden", action_at=now))
        self.db.commit()

        result = cleanup_unused_jobs(limit=10)

        self.assertEqual(result["deleted"], 1)
        self.assertEqual(self.db.query(Job).filter(Job.id == job_id).count(), 0)
        self.assertEqual(self.db.query(UserJob).filter(UserJob.job_id == job_id).count(), 0)
        self.assertEqual(self.db.query(JobTombstone).filter(JobTombstone.fingerprint == fp).count(), 0)

    def test_cleanup_hidden_job_keeps_shared_assignment_for_other_user(self):
        now = utcnow_naive() - timedelta(days=90)
        self.db.add(User(id=2, name="Other User", jobcenter_aktenzeichen="2000", is_active=0))
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        job_id = int(job.id)
        self.db.add(UserJob(user_id=1, job_id=job_id))
        self.db.add(UserJob(user_id=2, job_id=job_id))
        self.db.add(JobAction(job_id=job_id, user_id=1, action_type="hidden", action_at=now))
        self.db.commit()

        result = cleanup_unused_jobs(limit=10)

        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["protected_skipped"], 1)
        self.assertIsNotNone(self.db.query(Job).filter(Job.id == job_id).first())
        remaining_user_ids = {
            user_id for (user_id,) in self.db.query(UserJob.user_id).filter(UserJob.job_id == job_id).all()
        }
        self.assertEqual(remaining_user_ids, {2})
        self.assertEqual(self.db.query(JobTombstone).filter(JobTombstone.fingerprint == fp).count(), 0)

    def test_cleanup_deleted_job_keeps_shared_assignment_without_tombstone(self):
        now = utcnow_naive() - timedelta(days=90)
        self.db.add(User(id=2, name="Other User", jobcenter_aktenzeichen="2000", is_active=0))
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        job_id = int(job.id)
        self.db.add(UserJob(user_id=1, job_id=job_id))
        self.db.add(UserJob(user_id=2, job_id=job_id))
        self.db.add(JobAction(job_id=job_id, user_id=1, action_type="deleted", action_at=now))
        self.db.commit()

        result = cleanup_unused_jobs(limit=10)

        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["protected_skipped"], 1)
        self.assertIsNotNone(self.db.query(Job).filter(Job.id == job_id).first())
        remaining_user_ids = {
            user_id for (user_id,) in self.db.query(UserJob.user_id).filter(UserJob.job_id == job_id).all()
        }
        self.assertEqual(remaining_user_ids, {2})
        self.assertEqual(self.db.query(JobTombstone).filter(JobTombstone.fingerprint == fp).count(), 0)

    def test_cleanup_keeps_applied_jobs_forever(self):
        now = utcnow_naive() - timedelta(days=30)
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        self.db.add(JobAction(job_id=job.id, action_type="deleted", action_at=now))
        self.db.add(JobAction(job_id=job.id, action_type="applied", action_at=now))
        self.db.commit()

        result = cleanup_unused_jobs(limit=10)

        self.assertEqual(result["deleted"], 0)
        self.assertIsNotNone(self.db.query(Job).filter(Job.id == job.id).first())
        self.assertEqual(self.db.query(JobTombstone).count(), 0)

    def test_cleanup_keeps_user_proof_jobs_forever(self):
        now = utcnow_naive() - timedelta(days=30)
        data = self._base_data("Berlin", "https://example.org/jobs/1", "ext-1")
        fp = build_fingerprint(data)
        job = create_job_from_normalized(data, fp=fp, now=now, score=1.0)
        self.db.add(job)
        self.db.flush()
        self.db.add(
            Proof(
                job_id=int(job.id),
                user_id=1,
                proof_type="gmail_sent",
                proof_ref="message-id:test",
                created_at=now,
            )
        )
        self.db.add(JobAction(job_id=job.id, action_type="deleted", action_at=now))
        self.db.commit()

        result = cleanup_unused_jobs(limit=10)

        self.assertEqual(result["deleted"], 0)
        self.assertIsNotNone(self.db.query(Job).filter(Job.id == job.id).first())
        proof = self.db.query(Proof).filter(Proof.job_id == int(job.id)).first()
        self.assertIsNotNone(proof)
        self.assertEqual(1, int(proof.user_id))
        self.assertEqual(self.db.query(JobTombstone).filter(JobTombstone.fingerprint == fp).count(), 0)


if __name__ == "__main__":
    unittest.main()
