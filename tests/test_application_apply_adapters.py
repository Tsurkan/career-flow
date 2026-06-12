import json
import unittest

from app.models import ApplicationPipeline, JobAction
from app.services.application_apply_adapters import prepare_apply_adapter_context
from app.services.jobs_actions import set_job_pipeline_apply_in_progress_action
from tests.db_testkit import build_test_sessionmaker
from tests.test_application_pipeline import _insert_job


class ApplicationApplyAdaptersTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_manual_web_apply_adapter_requires_manual_confirmation(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Adapter Job")
            db.add(ApplicationPipeline(job_id=job.id, user_id=1, status="reviewed", created_by="test"))
            db.commit()

            adapter = prepare_apply_adapter_context(db, job_id=int(job.id))

            assert adapter is not None
            self.assertEqual("manual_web", adapter.adapter_id)
            self.assertTrue(adapter.manual_confirmation_required)
            self.assertFalse(adapter.can_auto_submit)
            self.assertEqual(job.url, adapter.next_url)
        finally:
            db.close()

    def test_start_apply_records_non_submitting_adapter_context(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Adapter Start Job")
            db.add(ApplicationPipeline(job_id=job.id, user_id=1, status="reviewed", created_by="test"))
            db.commit()

            exists, changed, error = set_job_pipeline_apply_in_progress_action(db, job_id=int(job.id))
            db.commit()

            self.assertTrue(exists)
            self.assertTrue(changed)
            self.assertFalse(error)
            action = (
                db.query(JobAction)
                .filter(JobAction.job_id == int(job.id), JobAction.action_type == "apply_adapter_prepared")
                .one()
            )
            payload = json.loads(action.payload_json or "{}")
            self.assertEqual("manual_web", payload["adapter_id"])
            self.assertTrue(payload["manual_confirmation_required"])
            self.assertFalse(payload["can_auto_submit"])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
