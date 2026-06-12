from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "benchmark_ingest_stats.py"


class PerfBenchmarkRunnerTest(unittest.TestCase):
    def test_benchmark_runner_writes_json_report(self):
        out = ROOT / "test-results" / "perf-benchmark-test.json"
        if out.exists():
            out.unlink()

        cmd = [
            sys.executable,
            str(SCRIPT),
            "--stats-iterations",
            "2",
            "--ingest-iterations",
            "12",
            "--seed-jobs",
            "40",
            "--output-json",
            str(out),
        ]
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(
            0,
            proc.returncode,
            msg=f"benchmark script failed\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        self.assertTrue(out.exists())
        payload = json.loads(out.read_text(encoding="utf-8"))
        self.assertIn("generated_at_utc", payload)
        self.assertIn("stats", payload)
        self.assertIn("ingest", payload)
        self.assertGreaterEqual(float(payload.get("total_runtime_ms") or 0.0), 0.0)

        stats = payload["stats"]
        ingest = payload["ingest"]
        self.assertEqual(2, int(stats["iterations"]))
        self.assertEqual(12, int(ingest["iterations"]))
        self.assertGreater(float(stats["latency_ms"]["avg"]), 0.0)
        self.assertGreater(float(ingest["throughput_ops_per_sec"]), 0.0)

    def test_benchmark_runner_reports_synthetic_failures(self):
        out = ROOT / "test-results" / "perf-benchmark-failures-test.json"
        if out.exists():
            out.unlink()

        cmd = [
            sys.executable,
            str(SCRIPT),
            "--stats-iterations",
            "1",
            "--ingest-iterations",
            "10",
            "--seed-jobs",
            "20",
            "--ingest-fail-every",
            "2",
            "--output-json",
            str(out),
        ]
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(
            0,
            proc.returncode,
            msg=f"benchmark script failed\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        payload = json.loads(out.read_text(encoding="utf-8"))
        ingest = payload["ingest"]
        self.assertEqual(10, int(ingest["iterations"]))
        self.assertGreater(int(ingest["error_count"]), 0)
        self.assertGreater(float(ingest["error_rate"]), 0.0)


if __name__ == "__main__":
    unittest.main()
