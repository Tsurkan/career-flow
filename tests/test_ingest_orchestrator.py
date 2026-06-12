import unittest
from unittest.mock import patch

from app.services.ingest_orchestrator import (
    run_all_ingests,
    run_ingest_guarded,
    sum_result_metric,
)


class IngestOrchestratorTest(unittest.TestCase):
    def test_run_ingest_guarded_returns_error_payload_on_exception(self):
        result = run_ingest_guarded("ba", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(result.get("source"), "ba")
        self.assertEqual(result.get("ok"), False)
        self.assertEqual(result.get("errors"), 1)
        self.assertIn("boom", result.get("error", ""))

    def test_sum_result_metric_ignores_invalid_values(self):
        total = sum_result_metric(
            {
                "a": {"created": 2},
                "b": {"created": "3"},
                "c": {"created": "x"},
                "d": {},
            },
            "created",
        )
        self.assertEqual(total, 5)

    @patch("app.services.ingest_orchestrator.run_arbeitnow_ingest")
    @patch("app.services.ingest_orchestrator.run_jooble_ingest")
    @patch("app.services.ingest_orchestrator.run_ba_ingest")
    @patch("app.services.ingest_orchestrator.run_gmail_ingest")
    @patch("app.services.ingest_orchestrator.run_kleinanzeigen_ingest")
    @patch("app.services.ingest_orchestrator.load_runtime_ingest_settings")
    def test_run_all_ingests_aggregates_result_metrics(
        self,
        mock_cfg,
        mock_kleinanzeigen,
        mock_gmail,
        mock_ba,
        mock_jooble,
        mock_arbeitnow,
    ):
        mock_cfg.return_value = {
            "ba": {
                "city": "Berlin",
                "radius_km": 30,
                "page_size": 50,
                "days": 2,
                "keywords": "python",
            },
            "jooble": {"keywords": "python", "location": "Berlin", "radius_km": 30},
            "arbeitnow": {
                "city": "Berlin",
                "city_targets": ["Berlin"],
                "radius_km": 30,
                "keywords": "python",
                "city_targets_csv": "Berlin",
            },
            "kleinanzeigen": {
                "city": "Berlin",
                "radius_km": 30,
                "keywords": "python",
            },
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
            },
        }
        mock_gmail.return_value = {
            "source": "gmail",
            "ok": True,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 0,
        }
        mock_ba.return_value = {
            "source": "ba",
            "ok": True,
            "fetched": 10,
            "created": 3,
            "updated": 2,
            "errors": 0,
        }
        mock_jooble.return_value = {
            "source": "jooble",
            "ok": True,
            "fetched": 7,
            "created": 2,
            "updated": 1,
            "errors": 0,
        }
        mock_arbeitnow.return_value = {
            "source": "arbeitnow",
            "ok": False,
            "fetched": 4,
            "created": 1,
            "updated": 0,
            "errors": 1,
        }
        mock_kleinanzeigen.return_value = {
            "source": "kleinanzeigen",
            "ok": True,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 0,
        }

        result = run_all_ingests(parallel=False)

        self.assertEqual(result.get("ok"), False)
        self.assertEqual(result.get("parallel"), False)
        self.assertEqual(result.get("fetched"), 21)
        self.assertEqual(result.get("created"), 6)
        self.assertEqual(result.get("updated"), 3)
        self.assertEqual(result.get("errors"), 1)
        self.assertEqual(
            set((result.get("sources") or {}).keys()),
            {"gmail", "ba", "jooble", "arbeitnow", "kleinanzeigen"},
        )

    @patch("app.services.ingest_orchestrator.run_arbeitnow_ingest")
    @patch("app.services.ingest_orchestrator.run_jooble_ingest")
    @patch("app.services.ingest_orchestrator.run_ba_ingest")
    @patch("app.services.ingest_orchestrator.run_gmail_ingest")
    @patch("app.services.ingest_orchestrator.run_kleinanzeigen_ingest")
    @patch("app.services.ingest_orchestrator.load_runtime_ingest_settings")
    def test_run_all_ingests_forwards_gmail_overrides(
        self,
        mock_cfg,
        mock_kleinanzeigen,
        mock_gmail,
        mock_ba,
        mock_jooble,
        mock_arbeitnow,
    ):
        mock_cfg.return_value = {
            "ba": {
                "city": "Berlin",
                "radius_km": 30,
                "page_size": 50,
                "days": 2,
                "keywords": "python",
            },
            "jooble": {"keywords": "python", "location": "Berlin", "radius_km": 30},
            "arbeitnow": {
                "city": "Berlin",
                "city_targets": ["Berlin"],
                "radius_km": 30,
                "keywords": "python",
                "city_targets_csv": "Berlin",
            },
            "kleinanzeigen": {
                "city": "Berlin",
                "radius_km": 30,
                "keywords": "python",
            },
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
            },
        }
        mock_gmail.return_value = {"source": "gmail", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_ba.return_value = {"source": "ba", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_jooble.return_value = {"source": "jooble", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_arbeitnow.return_value = {"source": "arbeitnow", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_kleinanzeigen.return_value = {"source": "kleinanzeigen", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}

        _ = run_all_ingests(
            parallel=False,
            gmail_query="",
            gmail_force_reprocess=True,
            gmail_backfill=True,
            gmail_max_messages=0,
        )

        mock_gmail.assert_called_once()
        kwargs = mock_gmail.call_args.kwargs
        self.assertEqual(kwargs.get("query"), "")
        self.assertTrue(bool(kwargs.get("force_reprocess")))
        self.assertTrue(bool(kwargs.get("backfill")))
        self.assertEqual(int(kwargs.get("max_messages")), 0)

    @patch("app.services.ingest_orchestrator.run_arbeitnow_ingest")
    @patch("app.services.ingest_orchestrator.run_jooble_ingest")
    @patch("app.services.ingest_orchestrator.run_ba_ingest")
    @patch("app.services.ingest_orchestrator.run_gmail_ingest")
    @patch("app.services.ingest_orchestrator.run_kleinanzeigen_ingest")
    @patch("app.services.ingest_orchestrator.load_runtime_ingest_settings")
    def test_run_all_ingests_respects_parallel_flag(
        self,
        mock_cfg,
        mock_kleinanzeigen,
        mock_gmail,
        mock_ba,
        mock_jooble,
        mock_arbeitnow,
    ):
        mock_cfg.return_value = {
            "ba": {
                "city": "Berlin",
                "radius_km": 30,
                "page_size": 50,
                "days": 2,
                "keywords": "python",
            },
            "jooble": {"keywords": "python", "location": "Berlin", "radius_km": 30},
            "arbeitnow": {
                "city": "Berlin",
                "city_targets": ["Berlin"],
                "radius_km": 30,
                "keywords": "python",
                "city_targets_csv": "Berlin",
            },
            "kleinanzeigen": {
                "city": "Berlin",
                "radius_km": 30,
                "keywords": "python",
            },
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
            },
        }
        mock_gmail.return_value = {"source": "gmail", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_ba.return_value = {"source": "ba", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_jooble.return_value = {"source": "jooble", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_arbeitnow.return_value = {"source": "arbeitnow", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_kleinanzeigen.return_value = {"source": "kleinanzeigen", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}

        result = run_all_ingests(parallel=True)

        self.assertEqual(result.get("parallel"), True)

    @patch("app.services.ingest_orchestrator._clear_cancelled_queued_task")
    @patch("app.services.ingest_orchestrator._task_cancel_requested")
    @patch("app.services.ingest_orchestrator.run_arbeitnow_ingest")
    @patch("app.services.ingest_orchestrator.run_jooble_ingest")
    @patch("app.services.ingest_orchestrator.run_ba_ingest")
    @patch("app.services.ingest_orchestrator.run_gmail_ingest")
    @patch("app.services.ingest_orchestrator.run_kleinanzeigen_ingest")
    @patch("app.services.ingest_orchestrator.load_runtime_ingest_settings")
    def test_run_all_ingests_skips_sources_cancelled_before_start(
        self,
        mock_cfg,
        mock_kleinanzeigen,
        mock_gmail,
        mock_ba,
        mock_jooble,
        mock_arbeitnow,
        mock_cancel_requested,
        mock_clear_cancelled,
    ):
        mock_cfg.return_value = {
            "ba": {
                "city": "Berlin",
                "radius_km": 30,
                "page_size": 50,
                "days": 2,
                "keywords": "python",
            },
            "jooble": {"keywords": "python", "location": "Berlin", "radius_km": 30},
            "arbeitnow": {
                "city": "Berlin",
                "city_targets": ["Berlin"],
                "radius_km": 30,
                "keywords": "python",
                "city_targets_csv": "Berlin",
            },
            "kleinanzeigen": {
                "city": "Berlin",
                "radius_km": 30,
                "keywords": "python",
            },
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
            },
        }
        mock_gmail.return_value = {"source": "gmail", "ok": False, "cancelled": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_cancel_requested.side_effect = lambda source: source != "gmail"

        result = run_all_ingests(parallel=False)

        mock_gmail.assert_called_once()
        mock_jooble.assert_not_called()
        mock_arbeitnow.assert_not_called()
        mock_kleinanzeigen.assert_not_called()
        mock_ba.assert_not_called()
        self.assertEqual(mock_clear_cancelled.call_count, 4)
        self.assertTrue(result["sources"]["jooble"]["skipped_before_start"])
        self.assertTrue(result["sources"]["ba"]["cancelled"])

    @patch("app.services.ingest_orchestrator.run_arbeitnow_ingest")
    @patch("app.services.ingest_orchestrator.run_jooble_ingest")
    @patch("app.services.ingest_orchestrator.run_ba_ingest")
    @patch("app.services.ingest_orchestrator.run_gmail_ingest")
    @patch("app.services.ingest_orchestrator.run_kleinanzeigen_ingest")
    @patch("app.services.ingest_orchestrator.load_runtime_ingest_settings")
    def test_run_all_ingests_forwards_ba_extra_params_to_primary_source(
        self,
        mock_cfg,
        mock_kleinanzeigen,
        mock_gmail,
        mock_ba,
        mock_jooble,
        mock_arbeitnow,
    ):
        mock_cfg.return_value = {
            "ba": {
                "city": "Berlin",
                "radius_km": 30,
                "page_size": 50,
                "days": 2,
                "keywords": "python",
                "extra_params": {"branche": 11},
            },
            "jooble": {"keywords": "python", "location": "Berlin", "radius_km": 30},
            "arbeitnow": {
                "city": "Berlin",
                "city_targets": ["Berlin"],
                "radius_km": 30,
                "keywords": "python",
                "city_targets_csv": "Berlin",
            },
            "kleinanzeigen": {
                "city": "Berlin",
                "radius_km": 30,
                "keywords": "python",
            },
            "gmail": {
                "label": "jobhunt_ingest",
                "query": "",
                "max_messages": 50,
                "credentials_file": "data/gmail_credentials_user_1.json",
                "token_file": "data/gmail_token_user_1.json",
            },
        }
        mock_gmail.return_value = {"source": "gmail", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_ba.return_value = {"source": "ba", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_jooble.return_value = {"source": "jooble", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_arbeitnow.return_value = {"source": "arbeitnow", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}
        mock_kleinanzeigen.return_value = {"source": "kleinanzeigen", "ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0}

        result = run_all_ingests(parallel=False)

        self.assertIn("ba", result.get("sources") or {})
        mock_ba.assert_called_once()
        self.assertEqual(mock_ba.call_args.kwargs.get("extra_params"), {"branche": 11})


if __name__ == "__main__":
    unittest.main()
