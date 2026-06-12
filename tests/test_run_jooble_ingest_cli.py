import unittest
from unittest.mock import MagicMock, patch

import app.cli.run_jooble_ingest as cli
import app.cli.run_ba_ingest as ba_cli


class RunJoobleIngestCliTest(unittest.TestCase):
    @patch("app.cli.run_jooble_ingest.run_jooble_ingest")
    @patch("app.cli.run_jooble_ingest.load_active_user_search_settings")
    @patch("app.cli.run_jooble_ingest.SessionLocal")
    @patch("app.cli.run_jooble_ingest.init_db")
    def test_cli_uses_active_user_search_settings(
        self,
        _mock_init_db,
        mock_session_local,
        mock_load_settings,
        mock_run_jooble,
    ):
        db = MagicMock()
        mock_session_local.return_value.__enter__.return_value = db
        mock_load_settings.return_value = {
            "keywords": "Python, Backend",
            "city": "Berlin",
            "radius_km": 40,
        }
        mock_run_jooble.return_value = {
            "ok": True,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 0,
        }

        cli.main()

        mock_load_settings.assert_called_once_with(db)
        mock_run_jooble.assert_called_once()
        kwargs = mock_run_jooble.call_args.kwargs
        self.assertEqual(kwargs.get("keywords"), "Python, Backend")
        self.assertEqual(kwargs.get("location"), "Berlin")
        self.assertEqual(kwargs.get("radius_km"), 40)


class RunBaIngestCliTest(unittest.TestCase):
    @patch("app.cli.run_ba_ingest.run_ba_ingest")
    @patch("app.cli.run_ba_ingest.compute_ba_days")
    @patch("app.cli.run_ba_ingest.get_ba_source_run")
    @patch("app.cli.run_ba_ingest.load_active_user_search_settings")
    @patch("app.cli.run_ba_ingest.SessionLocal")
    @patch("app.cli.run_ba_ingest.init_db")
    def test_cli_uses_active_user_search_settings(
        self,
        _mock_init_db,
        mock_session_local,
        mock_load_settings,
        mock_get_source_run,
        mock_compute_days,
        mock_run_ba,
    ):
        db = MagicMock()
        source_run = MagicMock()
        mock_session_local.return_value.__enter__.return_value = db
        mock_get_source_run.return_value = source_run
        mock_compute_days.return_value = 7
        mock_load_settings.return_value = {
            "keywords": "Java",
            "city": "Hamburg",
            "radius_km": 25,
        }
        mock_run_ba.return_value = {
            "ok": True,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 0,
        }

        ba_cli.main()

        mock_load_settings.assert_called_once_with(db)
        mock_compute_days.assert_called_once_with(source_run, "Hamburg", 25, "Java")
        mock_run_ba.assert_called_once()
        kwargs = mock_run_ba.call_args.kwargs
        self.assertEqual(kwargs.get("keywords"), "Java")
        self.assertEqual(kwargs.get("city"), "Hamburg")
        self.assertEqual(kwargs.get("radius_km"), 25)


if __name__ == "__main__":
    unittest.main()
