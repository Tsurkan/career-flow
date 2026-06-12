import unittest

from app.main import app
import app.web.routes.ingest as ingest_routes


class IngestGmailRouteTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_backfill_params_are_forwarded(self):
        captured = {}
        original = ingest_routes.run_gmail_ingest
        original_submit = ingest_routes.submit_ingest_job
        original_busy = ingest_routes.get_busy_sources
        original_cfg = ingest_routes.load_runtime_ingest_settings

        def _fake_run_gmail_ingest(**kwargs):
            captured.update(kwargs)
            return {"ok": True, "source": "gmail"}

        def _fake_submit_ingest_job(*, sources, runner):
            result = runner()
            return {"ok": True, "started": True, "background": True, "sources": list(sources), "result": result}

        ingest_routes.run_gmail_ingest = _fake_run_gmail_ingest
        ingest_routes.submit_ingest_job = _fake_submit_ingest_job
        ingest_routes.get_busy_sources = lambda _db, _sources: []
        ingest_routes.load_runtime_ingest_settings = lambda: {
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
                "enabled": True,
                "errors": [],
            }
        }
        try:
            resp = self.client.post(
                "/ingest/gmail",
                data={
                    "label": "jobhunt_ingest",
                    "query": "from:info@jobagent.stepstone.de",
                    "backfill": "1",
                    "max_messages": "0",
                },
            )
        finally:
            ingest_routes.run_gmail_ingest = original
            ingest_routes.submit_ingest_job = original_submit
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertTrue(payload.get("ok"))
        self.assertTrue(payload.get("started"))
        self.assertEqual(captured.get("label"), "jobhunt_ingest")
        self.assertEqual(captured.get("query"), "from:info@jobagent.stepstone.de")
        self.assertIn("max_messages", captured)
        self.assertEqual(int(captured.get("max_messages")), 0)
        self.assertTrue(bool(captured.get("backfill")))

    def test_explicit_empty_query_is_forwarded(self):
        captured = {}
        original = ingest_routes.run_gmail_ingest
        original_submit = ingest_routes.submit_ingest_job
        original_busy = ingest_routes.get_busy_sources
        original_cfg = ingest_routes.load_runtime_ingest_settings

        def _fake_run_gmail_ingest(**kwargs):
            captured.update(kwargs)
            return {"ok": True, "source": "gmail"}

        def _fake_submit_ingest_job(*, sources, runner):
            result = runner()
            return {"ok": True, "started": True, "background": True, "sources": list(sources), "result": result}

        ingest_routes.run_gmail_ingest = _fake_run_gmail_ingest
        ingest_routes.submit_ingest_job = _fake_submit_ingest_job
        ingest_routes.get_busy_sources = lambda _db, _sources: []
        ingest_routes.load_runtime_ingest_settings = lambda: {
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
                "enabled": True,
                "errors": [],
            }
        }
        try:
            resp = self.client.post(
                "/ingest/gmail",
                data={
                    "label": "jobhunt_ingest",
                    "query": "",
                    "backfill": "1",
                    "force_reprocess": "1",
                    "max_messages": "0",
                },
            )
        finally:
            ingest_routes.run_gmail_ingest = original
            ingest_routes.submit_ingest_job = original_submit
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertTrue(payload.get("ok"))
        self.assertTrue(payload.get("started"))
        self.assertEqual(captured.get("query"), "")
        self.assertTrue(bool(captured.get("force_reprocess")))

    def test_next_param_redirects_instead_of_json(self):
        original_submit = ingest_routes.submit_ingest_job
        original_busy = ingest_routes.get_busy_sources
        original_cfg = ingest_routes.load_runtime_ingest_settings

        def _fake_submit_ingest_job(*, sources, runner):
            _ = (sources, runner)
            return {"ok": True, "started": True, "background": True}

        ingest_routes.submit_ingest_job = _fake_submit_ingest_job
        ingest_routes.get_busy_sources = lambda _db, _sources: []
        ingest_routes.load_runtime_ingest_settings = lambda: {
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
                "enabled": True,
                "errors": [],
            }
        }
        try:
            resp = self.client.post(
                "/ingest/gmail",
                data={
                    "label": "jobhunt_ingest",
                    "query": "",
                    "backfill": "0",
                    "next": "/jobs",
                },
            )
        finally:
            ingest_routes.submit_ingest_job = original_submit
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith("/jobs"))

    def test_busy_gmail_run_is_blocked(self):
        original_run = ingest_routes.run_gmail_ingest
        original_busy = ingest_routes.get_busy_sources
        ingest_routes.get_busy_sources = lambda _db, _sources: ["stepstone_email"]

        def _should_not_run(**_kwargs):
            raise AssertionError("run_gmail_ingest should not be called while busy")

        ingest_routes.run_gmail_ingest = _should_not_run
        try:
            resp = self.client.post("/ingest/gmail", data={"backfill": "1"})
        finally:
            ingest_routes.run_gmail_ingest = original_run
            ingest_routes.get_busy_sources = original_busy

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertFalse(bool(payload.get("ok")))
        self.assertTrue(bool(payload.get("busy")))
        self.assertIn("stepstone_email", payload.get("busy_sources") or [])

    def test_gmail_route_rejects_when_source_not_configured(self):
        original_busy = ingest_routes.get_busy_sources
        original_cfg = ingest_routes.load_runtime_ingest_settings
        ingest_routes.get_busy_sources = lambda _db, _sources: []
        ingest_routes.load_runtime_ingest_settings = lambda: {
            "gmail": {
                "label": "",
                "query": "",
                "max_messages": 50,
                "credentials_file": "",
                "token_file": "",
                "enabled": False,
                "errors": ["gmail_label_required"],
            }
        }
        try:
            resp = self.client.post("/ingest/gmail")
        finally:
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertFalse(bool(payload.get("ok")))
        self.assertEqual(payload.get("error"), "Gmail-источник не настроен для активного пользователя.")
        self.assertIn("validation_errors", payload)


if __name__ == "__main__":
    unittest.main()
