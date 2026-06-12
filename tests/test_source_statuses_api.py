import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.main import app
import app.web.routes.ingest as ingest_routes
import app.web.routes.jobs as jobs_routes
from app.db import SessionLocal
from app.models import User, UserSearchSettings
from app.services.user_context import ensure_default_users


class SourceStatusesApiTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_api_source_statuses_includes_known_sources_on_empty_db(self):
        resp = self.client.get("/api/source-statuses")

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        rows = payload.get("sources") or []
        sources = {str(row.get("source") or "") for row in rows}
        self.assertTrue({"ba", "jooble", "arbeitnow", "kleinanzeigen"}.issubset(sources))
        self.assertFalse({"stepstone_email", "indeed_email"}.issubset(sources))

    def test_api_source_statuses_keeps_quality_fields(self):
        original = ingest_routes.build_source_statuses
        ingest_routes.build_source_statuses = lambda _db, **_kwargs: [
            {
                "source": "ba",
                "status_key": "ok",
                "status_label": "ok",
                "progress_pct": None,
                "progress_detail": "",
                "running_since_unix": None,
                "last_success": "01.03.2026 12:00",
                "last_run": "01.03.2026 12:00",
                "fetched": 10,
                "created": 3,
                "quality_pct": 88,
                "quality_total": 9,
                "quality_top_missing": "published_at 11%",
                "last_error": "",
            }
        ]
        try:
            resp = self.client.get("/api/source-statuses")
        finally:
            ingest_routes.build_source_statuses = original

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        rows = payload.get("sources") or []
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.get("source"), "ba")
        self.assertEqual(row.get("quality_pct"), 88)
        self.assertEqual(row.get("quality_total"), 9)
        self.assertEqual(row.get("quality_top_missing"), "published_at 11%")

    def test_api_source_statuses_includes_gmail_when_enabled(self):
        original_cfg = ingest_routes.load_runtime_ingest_settings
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
            resp = self.client.get("/api/source-statuses")
        finally:
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        rows = payload.get("sources") or []
        sources = {str(row.get("source") or "") for row in rows}
        self.assertTrue({"stepstone_email", "indeed_email"}.issubset(sources))

    def test_api_jobs_smart_alerts_contract(self):
        original = jobs_routes.build_smart_alerts
        jobs_routes.build_smart_alerts = lambda _db, _q, format_dt: {
            "window_start": format_dt(None),
            "window_end": format_dt(None),
            "window_kind": "last_24h",
            "new_total": 4,
            "remote_total": 2,
            "remote_pct": 50,
            "top_companies": [{"name": "Acme", "count": 2}],
            "top_sources": [{"source": "ba", "count": 3}],
        }
        try:
            resp = self.client.get("/api/jobs-smart-alerts")
        finally:
            jobs_routes.build_smart_alerts = original

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        alerts = payload.get("smart_alerts") or {}
        self.assertEqual(alerts.get("new_total"), 4)
        self.assertEqual(alerts.get("remote_total"), 2)
        self.assertEqual((alerts.get("top_sources") or [])[0].get("source"), "ba")

    def test_ingest_stop_requests_cancel_for_busy_sources(self):
        original_busy = ingest_routes.get_busy_sources
        original_cancel = ingest_routes.request_source_run_cancel
        ingest_routes.get_busy_sources = lambda _db, _sources: ["ba"]
        ingest_routes.request_source_run_cancel = lambda _db, sources: list(sources)
        try:
            resp = self.client.post("/ingest/stop")
        finally:
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.request_source_run_cancel = original_cancel

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("requested_sources"), ["ba"])
        self.assertEqual(payload.get("running"), True)

    def test_clear_source_statuses_rejects_busy_runs(self):
        original_busy = ingest_routes.get_busy_sources
        ingest_routes.get_busy_sources = lambda _db, _sources: ["ba"]
        try:
            resp = self.client.post("/source-statuses/clear")
        finally:
            ingest_routes.get_busy_sources = original_busy

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("busy"), True)

    def test_single_ingest_rejects_busy_source(self):
        original_busy = ingest_routes.get_busy_sources
        original_run = ingest_routes.run_jooble_ingest

        def fail_if_called(**_kwargs):
            raise AssertionError("run_jooble_ingest should not be called for a busy source")

        ingest_routes.get_busy_sources = lambda _db, sources: ["jooble"] if "jooble" in sources else []
        ingest_routes.run_jooble_ingest = fail_if_called
        try:
            resp = self.client.post("/ingest/jooble")
        finally:
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.run_jooble_ingest = original_run

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("busy"), True)
        self.assertEqual(payload.get("busy_sources"), ["jooble"])
        self.assertEqual(
            payload.get("error"),
            "Обновление уже запущено. Дождитесь завершения текущего прогона.",
        )

    def test_single_ingest_starts_background_job(self):
        captured = {}
        original_busy = ingest_routes.get_busy_sources
        original_submit = ingest_routes.submit_ingest_job
        original_cfg = ingest_routes.load_runtime_ingest_settings

        ingest_routes.get_busy_sources = lambda _db, _sources: []
        ingest_routes.load_runtime_ingest_settings = lambda: {
            "jooble": {"keywords": "python", "location": "Berlin", "radius_km": 30}
        }

        def fake_submit_ingest_job(*, sources, runner):
            captured["sources"] = list(sources)
            captured["runner"] = runner
            return {"ok": True, "started": True, "background": True, "sources": list(sources)}

        ingest_routes.submit_ingest_job = fake_submit_ingest_job
        try:
            resp = self.client.post("/ingest/jooble")
        finally:
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.submit_ingest_job = original_submit
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertTrue(payload.get("started"))
        self.assertTrue(payload.get("background"))
        self.assertEqual(captured.get("sources"), ["jooble"])

    def test_ba_it_single_ingest_aliases_to_primary_ba_job(self):
        captured = {}
        original_busy = ingest_routes.get_busy_sources
        original_submit = ingest_routes.submit_ingest_job
        original_cfg = ingest_routes.load_runtime_ingest_settings

        ingest_routes.get_busy_sources = lambda _db, _sources: []
        ingest_routes.load_runtime_ingest_settings = lambda: {
            "ba": {
                "city": "Berlin",
                "radius_km": 100,
                "page_size": 100,
                "days": 3,
                "keywords": "",
                "extra_params": {"branche": 11},
            }
        }

        def fake_submit_ingest_job(*, sources, runner):
            captured["sources"] = list(sources)
            captured["runner"] = runner
            return {"ok": True, "started": True, "background": True, "sources": list(sources)}

        ingest_routes.submit_ingest_job = fake_submit_ingest_job
        try:
            resp = self.client.post("/ingest/ba-it-100km")
        finally:
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.submit_ingest_job = original_submit
            ingest_routes.load_runtime_ingest_settings = original_cfg

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertTrue(payload.get("started"))
        self.assertTrue(payload.get("background"))
        self.assertEqual(captured.get("sources"), ["ba"])

    def test_ingest_all_skips_busy_sources_and_starts_remaining_sources(self):
        original_busy = ingest_routes.get_busy_sources
        original_submit = ingest_routes.submit_ingest_job
        captured = {}
        ingest_routes.get_busy_sources = lambda _db, _sources: ["jooble"]

        def fake_submit_ingest_job(*, sources, runner):
            captured["sources"] = list(sources)
            captured["runner"] = runner
            return {"ok": True, "started": True, "background": True, "sources": list(sources)}

        ingest_routes.submit_ingest_job = fake_submit_ingest_job
        try:
            resp = self.client.post("/ingest/all")
        finally:
            ingest_routes.get_busy_sources = original_busy
            ingest_routes.submit_ingest_job = original_submit

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertTrue(payload.get("started"))
        self.assertEqual(payload.get("skipped_busy_sources"), ["jooble"])
        self.assertNotIn("jooble", captured.get("sources") or [])

    def test_ingest_stop_sanitizes_external_next_redirect(self):
        resp = self.client.post("/ingest/stop?next=https://example.com/phish")

        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith("/jobs"))

    def test_post_rejects_cross_site_origin(self):
        resp = self.client.post(
            "/ingest/stop",
            headers={"Origin": "https://evil.example"},
        )

        self.assertEqual(resp.status_code, 403)

    def test_post_allows_same_origin(self):
        resp = self.client.post(
            "/ingest/stop",
            headers={"Origin": "http://localhost"},
        )

        self.assertIn(resp.status_code, {200, 302})

    def test_api_source_statuses_are_user_scoped_for_gmail(self):
        db = SessionLocal()
        try:
            ensure_default_users(db)
            users = db.query(User).order_by(User.id.asc()).all()
            while len(users) < 2:
                next_idx = len(users) + 1
                db.add(
                    User(
                        name=f"User {next_idx}",
                        jobcenter_aktenzeichen=f"1004.{next_idx:06d}",
                        is_active=0,
                    )
                )
                db.commit()
                users = db.query(User).order_by(User.id.asc()).all()
            self.assertGreaterEqual(len(users), 2)
            user_a = users[0]
            user_b = users[1]
        finally:
            db.close()

        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cred_file = tmp_path / "gmail_credentials.json"
            token_file = tmp_path / "gmail_token.json"
            cred_file.write_text("{}", encoding="utf-8")
            token_file.write_text("{}", encoding="utf-8")

            db = SessionLocal()
            try:
                row_a = db.query(UserSearchSettings).filter(UserSearchSettings.user_id == int(user_a.id)).first()
                if row_a is None:
                    row_a = UserSearchSettings(user_id=int(user_a.id))
                    db.add(row_a)
                row_a.gmail_label = "Работа рассылки"
                row_a.gmail_credentials_file = str(cred_file)
                row_a.gmail_token_file = str(token_file)
                row_a.gmail_max_messages = 50

                row_b = db.query(UserSearchSettings).filter(UserSearchSettings.user_id == int(user_b.id)).first()
                if row_b is None:
                    row_b = UserSearchSettings(user_id=int(user_b.id))
                    db.add(row_b)
                row_b.gmail_label = ""
                row_b.gmail_credentials_file = ""
                row_b.gmail_token_file = ""
                row_b.gmail_max_messages = 50
                db.commit()
            finally:
                db.close()

            client_a = app.test_client()
            client_b = app.test_client()

            resp_switch_a = client_a.post("/users/switch", data={"user_id": str(int(user_a.id)), "next": "/jobs"})
            self.assertEqual(resp_switch_a.status_code, 302)
            resp_switch_b = client_b.post("/users/switch", data={"user_id": str(int(user_b.id)), "next": "/jobs"})
            self.assertEqual(resp_switch_b.status_code, 302)

            resp_a = client_a.get("/api/source-statuses")
            resp_b = client_b.get("/api/source-statuses")
            self.assertEqual(resp_a.status_code, 200)
            self.assertEqual(resp_b.status_code, 200)

            rows_a = (resp_a.get_json(silent=True) or {}).get("sources") or []
            rows_b = (resp_b.get_json(silent=True) or {}).get("sources") or []
            sources_a = {str(row.get("source") or "") for row in rows_a}
            sources_b = {str(row.get("source") or "") for row in rows_b}

            self.assertTrue({"stepstone_email", "indeed_email"}.issubset(sources_a))
            self.assertFalse({"stepstone_email", "indeed_email"}.issubset(sources_b))


if __name__ == "__main__":
    unittest.main()
