from __future__ import annotations
# ruff: noqa: E402

import argparse
import os
import json
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# Keep benchmark self-contained even if local .env targets external Postgres.
os.environ["JOBHUNT_DATABASE_URL"] = "postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/careerflow_test"

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Application, Job, JobAction, UserJob
from app.services import ingest_orchestrator
from app.services import stats as stats_service
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user


@dataclass(frozen=True)
class BenchmarkConfig:
    stats_iterations: int
    ingest_iterations: int
    seed_jobs: int
    ingest_fail_every: int


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((len(ordered) - 1) * max(0.0, min(1.0, pct))))
    return ordered[idx]


def _insert_seed_data(db, *, seed_jobs: int) -> None:
    now = utc_now_naive()
    active_user_id = int(get_active_user(db).id)
    benchmark_job_ids = [
        int(job_id)
        for (job_id,) in (
            db.query(Job.id)
            .filter(
                Job.external_id.like("bench-%"),
                Job.source.in_(["ba", "jooble"]),
            )
            .all()
        )
    ]
    if benchmark_job_ids:
        db.query(Application).filter(Application.job_id.in_(benchmark_job_ids)).delete(
            synchronize_session=False
        )
        db.query(JobAction).filter(JobAction.job_id.in_(benchmark_job_ids)).delete(
            synchronize_session=False
        )
        db.query(UserJob).filter(UserJob.job_id.in_(benchmark_job_ids)).delete(
            synchronize_session=False
        )
        db.query(Job).filter(Job.id.in_(benchmark_job_ids)).delete(synchronize_session=False)
        db.flush()

    for idx in range(max(1, int(seed_jobs))):
        source = "ba" if idx % 2 == 0 else "jooble"
        title = f"Benchmark Role {idx:04d}"
        company = f"Benchmark Company {idx:04d}"
        city = "Berlin" if idx % 3 else "Munich"
        job = Job(
            source=source,
            external_id=f"bench-{source}-{idx}",
            fingerprint=make_fingerprint(company, title),
            title=title,
            company_name=company,
            company_city=city,
            company_site=None,
            location_text=city,
            country="DE",
            is_remote=1 if idx % 5 == 0 else 0,
            distance_km=None,
            url=f"https://example.org/benchmark/{idx}",
            description_text="Benchmark vacancy text",
            description_html=None,
            salary_text=None,
            source_meta_json=None,
            language_guess="de",
            seniority_guess="mid",
            employment_type_guess="fulltime",
            tags_json=json.dumps(["python", "backend"] if idx % 2 == 0 else ["sql", "api"], ensure_ascii=False),
            score=float(40 + (idx % 60)),
            published_at=now - timedelta(days=idx % 30),
            first_seen_at=now - timedelta(days=idx % 30),
            last_seen_at=now,
            relisted_count=0,
            is_excluded=0,
            is_recruiter_guess=0,
            is_zeitarbeit_guess=0,
            is_pav_guess=0,
        )
        db.add(job)
        db.flush()
        db.add(
            UserJob(
                user_id=active_user_id,
                job_id=job.id,
                score=float(40 + (idx % 60)),
                is_excluded=0,
            )
        )
        if idx % 2 == 0:
            result = "reply" if idx % 8 == 0 else ""
            db.add(
                Application(
                    job_id=job.id,
                    user_id=active_user_id,
                    bewerbungsdatum=now - timedelta(days=(idx % 10) + 1),
                    unternehmen_name=company,
                    unternehmen_city=city,
                    stellenbeschreibung_title=title,
                    art_der_bewerbung=3,
                    ergebnis=result,
                    ergebnis_datum=(now - timedelta(days=1)) if result else None,
                )
            )
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=active_user_id,
                    action_type="applied",
                    action_at=now - timedelta(days=(idx % 10) + 1),
                )
            )
            if result:
                db.add(
                    JobAction(
                        job_id=job.id,
                        user_id=active_user_id,
                        action_type="reply",
                        action_at=now - timedelta(days=idx % 5),
                    )
                )
    db.commit()


def run_stats_benchmark(*, iterations: int, seed_jobs: int) -> dict[str, Any]:
    engine = create_engine("postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/careerflow_test", )
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        _insert_seed_data(db, seed_jobs=seed_jobs)
    finally:
        db.close()

    original_session_local = stats_service.SessionLocal
    stats_service.SessionLocal = Session
    durations_ms: list[float] = []
    try:
        # Warm-up run to stabilize one-time import/ORM costs.
        _ = stats_service.build_stats(days=90)
        for _ in range(max(1, int(iterations))):
            started = time.perf_counter()
            _ = stats_service.build_stats(days=90)
            durations_ms.append((time.perf_counter() - started) * 1000.0)
    finally:
        stats_service.SessionLocal = original_session_local
        engine.dispose()

    total_ms = sum(durations_ms)
    return {
        "iterations": len(durations_ms),
        "seed_jobs": int(seed_jobs),
        "latency_ms": {
            "min": round(min(durations_ms), 3) if durations_ms else 0.0,
            "median": round(_percentile(durations_ms, 0.5), 3),
            "p95": round(_percentile(durations_ms, 0.95), 3),
            "max": round(max(durations_ms), 3) if durations_ms else 0.0,
            "avg": round((total_ms / len(durations_ms)) if durations_ms else 0.0, 3),
        },
    }


def run_ingest_benchmark(*, iterations: int, fail_every: int) -> dict[str, Any]:
    durations_ms: list[float] = []
    ok_count = 0
    error_count = 0

    for idx in range(1, max(1, int(iterations)) + 1):
        def _runner():
            if int(fail_every) > 0 and idx % int(fail_every) == 0:
                raise RuntimeError("synthetic benchmark failure")
            return {
                "source": "benchmark",
                "fetched": 1,
                "created": 1,
                "updated": 0,
                "errors": 0,
                "ok": True,
            }

        started = time.perf_counter()
        result = ingest_orchestrator.run_ingest_guarded("benchmark", _runner, user_id=1)
        durations_ms.append((time.perf_counter() - started) * 1000.0)
        if bool(result.get("ok")):
            ok_count += 1
        else:
            error_count += 1

    total_sec = max(1e-9, sum(durations_ms) / 1000.0)
    return {
        "iterations": len(durations_ms),
        "fail_every": int(fail_every),
        "ok_count": int(ok_count),
        "error_count": int(error_count),
        "error_rate": round((error_count / len(durations_ms)) if durations_ms else 0.0, 6),
        "throughput_ops_per_sec": round(len(durations_ms) / total_sec, 3),
        "latency_ms": {
            "min": round(min(durations_ms), 3) if durations_ms else 0.0,
            "median": round(_percentile(durations_ms, 0.5), 3),
            "p95": round(_percentile(durations_ms, 0.95), 3),
            "max": round(max(durations_ms), 3) if durations_ms else 0.0,
            "avg": round((sum(durations_ms) / len(durations_ms)) if durations_ms else 0.0, 3),
        },
    }


def run_benchmarks(config: BenchmarkConfig) -> dict[str, Any]:
    started = time.perf_counter()
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": {
            "stats_iterations": int(config.stats_iterations),
            "ingest_iterations": int(config.ingest_iterations),
            "seed_jobs": int(config.seed_jobs),
            "ingest_fail_every": int(config.ingest_fail_every),
        },
        "stats": run_stats_benchmark(
            iterations=int(config.stats_iterations),
            seed_jobs=int(config.seed_jobs),
        ),
        "ingest": run_ingest_benchmark(
            iterations=int(config.ingest_iterations),
            fail_every=int(config.ingest_fail_every),
        ),
    }
    payload["total_runtime_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return payload


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run lightweight ingest/stats performance benchmark.")
    parser.add_argument("--stats-iterations", type=int, default=8, help="How many timed build_stats() runs to execute.")
    parser.add_argument("--ingest-iterations", type=int, default=200, help="How many ingest guard runs to execute.")
    parser.add_argument("--seed-jobs", type=int, default=500, help="How many synthetic jobs to seed for stats benchmark.")
    parser.add_argument(
        "--ingest-fail-every",
        type=int,
        default=0,
        help="Inject one synthetic ingest failure every N iterations (0 disables failures).",
    )
    parser.add_argument(
        "--output-json",
        type=str,
        default="",
        help="Optional file path for JSON report output.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    config = BenchmarkConfig(
        stats_iterations=max(1, int(args.stats_iterations)),
        ingest_iterations=max(1, int(args.ingest_iterations)),
        seed_jobs=max(1, int(args.seed_jobs)),
        ingest_fail_every=max(0, int(args.ingest_fail_every)),
    )
    report = run_benchmarks(config)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)

    out_path = str(args.output_json or "").strip()
    if out_path:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
