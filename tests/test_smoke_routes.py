import json
import re
import unittest

from app.db import engine
from app.main import app
from tests.frontend_contract_helpers import ROOT, dataset_key_to_attr, js_call_args


class SmokeRoutesTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_root_redirects_to_jobs(self):
        resp = self.client.get("/", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith("/jobs"))

    def test_health_removed(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 404)

    def test_debug_cities_removed(self):
        resp = self.client.get("/debug/cities")
        self.assertEqual(resp.status_code, 404)

    def test_core_pages_render(self):
        for path in (
            "/jobs",
            "/profile",
            "/applications/pipeline",
            "/settings/search",
            "/reports",
            "/reports/history",
            "/jobcenter",
            "/jobcenter/reports",
            "/stats",
        ):
            with self.subTest(path=path):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 200)

    def test_jobs_page_runtime_contract(self):
        resp = self.client.get("/jobs")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        script_order = [
            "dom_helpers.js",
            "jobs_page_shared.js",
            "jobs_page_filters.js",
            "jobs_page_smart_alerts.js",
            "jobs_page_source_statuses.js",
            "jobs_page_workspace.js",
            "jobs_page.js",
        ]
        last_index = -1
        for script_name in script_order:
            with self.subTest(script=script_name):
                index = html.find(script_name)
                self.assertGreater(index, last_index)
                last_index = index
        shared_source = (ROOT / "app/web/static/jobs_page_shared.js").read_text(encoding="utf-8")
        self.assertIn("Missing JobhuntDom helpers", shared_source)
        self.assertNotIn(".innerHTML", shared_source)

        helper_source = (ROOT / "app/web/static/dom_helpers.js").read_text(encoding="utf-8")
        self.assertNotIn("window.open", helper_source)
        self.assertNotIn("global.open", helper_source)
        self.assertNotIn("execCommand", helper_source)

        match = re.search(
            r'<script type="application/json" id="jobs-page-config">(.+?)</script>',
            html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match)
        config = json.loads(match.group(1))
        for key in (
            "active_user_id",
            "action_source_map",
            "endpoints",
            "messages",
            "source_action_map",
            "source_group_specs",
            "source_label_map",
            "storage",
        ):
            with self.subTest(config_key=key):
                self.assertIn(key, config)
        required_messages = {
            *re.findall(
                r'requireValue\(messages,\s*"([^"]+)"',
                (ROOT / "app/web/static/jobs_page_source_statuses.js").read_text(encoding="utf-8"),
            ),
            *js_call_args("app/web/static/jobs_page_smart_alerts.js", "requireMessage"),
        }
        required_messages.discard("alerts")
        for key in sorted(required_messages | {"alerts"}):
            with self.subTest(message_key=key):
                self.assertIn(key, config["messages"])
        for key in ("ok", "error", "interrupted", "never", "queued", "running"):
            with self.subTest(status_label_key=key):
                self.assertIn(key, config["messages"]["status_label"])
        for key in ("new_jobs", "remote_jobs", "top_companies", "top_sources"):
            with self.subTest(alert_key=key):
                self.assertIn(key, config["messages"]["alerts"])

    def test_preserve_scroll_does_not_copy_link_scroll_to_target_page(self):
        source = (ROOT / "app/web/templates/_preserve_scroll_inline.html").read_text(encoding="utf-8")
        self.assertIn("persistScroll(targetUrl, { copyToTarget: false });", source)
        self.assertIn("persistScroll(targetUrl, { copyToTarget: true });", source)

    def test_pipeline_page_runtime_config_contract(self):
        resp = self.client.get("/applications/pipeline")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        match = re.search(r'<script(?P<attrs>[^>]*id="pipeline-page-config"[^>]*)></script>', html, flags=re.DOTALL)
        self.assertIsNotNone(match)
        attrs = match.group("attrs")
        for attr in sorted(
            dataset_key_to_attr(key)
            for key in js_call_args("app/web/static/applications_pipeline.js", "requireConfig")
        ):
            with self.subTest(attr=attr):
                self.assertIn(attr + "=", attrs)

    def test_search_settings_runtime_messages_contract(self):
        resp = self.client.get("/settings/search")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        match = re.search(
            r'<script type="application/json" id="search-settings-messages">\s*(?P<json>\{.*?\})\s*</script>',
            html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match)
        messages = json.loads(match.group("json"))
        for key in sorted(js_call_args("app/web/static/search_settings_page.js", "msg")):
            with self.subTest(message_key=key):
                self.assertIn(key, messages)

    def test_jobs_page_query_params_contract(self):
        resp = self.client.get(
            "/jobs",
            query_string={
                "q": "python data",
                "sort": "company",
                "source_mode": "custom",
                "show_excluded": "1",
                "show_hidden": "1",
                "show_online": "1",
            },
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('name="source_mode" value="custom"', html)
        self.assertIn('name="next" value="/jobs"', html)
        self.assertIn('name="show_excluded" value="1" checked', html)
        self.assertIn('name="show_hidden" value="1" checked', html)
        self.assertIn('name="q" value="python data"', html)
        self.assertIn('<option value="company" selected>', html)

    @classmethod
    def tearDownClass(_cls):
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
