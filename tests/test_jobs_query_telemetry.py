from __future__ import annotations

from unittest.mock import patch

import app.services.jobs_query_telemetry as telemetry


def test_log_jobs_query_telemetry_skips_when_disabled():
    original_enabled = telemetry.settings.jobs_query_telemetry_enabled
    try:
        object.__setattr__(telemetry.settings, "jobs_query_telemetry_enabled", False)
        with patch.object(telemetry.LOGGER, "log") as log_mock:
            telemetry.log_jobs_query_telemetry(
                "jobs.list",
                duration_ms=120,
                total_rows=10,
                page_rows=5,
            )
        log_mock.assert_not_called()
    finally:
        object.__setattr__(telemetry.settings, "jobs_query_telemetry_enabled", original_enabled)


def test_log_jobs_query_telemetry_info_when_fast():
    original_enabled = telemetry.settings.jobs_query_telemetry_enabled
    original_slow = telemetry.settings.jobs_query_slow_ms
    try:
        object.__setattr__(telemetry.settings, "jobs_query_telemetry_enabled", True)
        object.__setattr__(telemetry.settings, "jobs_query_slow_ms", 500)
        with patch.object(telemetry.LOGGER, "log") as log_mock:
            telemetry.log_jobs_query_telemetry("jobs.list", duration_ms=120)
        assert log_mock.call_count == 1
        level = log_mock.call_args.args[0]
        assert int(level) == 20  # logging.INFO
    finally:
        object.__setattr__(telemetry.settings, "jobs_query_telemetry_enabled", original_enabled)
        object.__setattr__(telemetry.settings, "jobs_query_slow_ms", original_slow)


def test_log_jobs_query_telemetry_warning_when_slow():
    original_enabled = telemetry.settings.jobs_query_telemetry_enabled
    original_slow = telemetry.settings.jobs_query_slow_ms
    try:
        object.__setattr__(telemetry.settings, "jobs_query_telemetry_enabled", True)
        object.__setattr__(telemetry.settings, "jobs_query_slow_ms", 100)
        with patch.object(telemetry.LOGGER, "log") as log_mock:
            telemetry.log_jobs_query_telemetry("jobs.list", duration_ms=320)
        assert log_mock.call_count == 1
        level = log_mock.call_args.args[0]
        assert int(level) == 30  # logging.WARNING
    finally:
        object.__setattr__(telemetry.settings, "jobs_query_telemetry_enabled", original_enabled)
        object.__setattr__(telemetry.settings, "jobs_query_slow_ms", original_slow)
