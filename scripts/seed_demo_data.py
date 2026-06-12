from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import SessionLocal, engine  # noqa: E402
from app.models import (  # noqa: E402
    Application,
    ApplicationDraft,
    ApplicationPipeline,
    CandidateProfile,
    CandidateProject,
    CandidateSkill,
    CompanyAlias,
    CompanyProfile,
    FilterProfile,
    FilterProfileChange,
    Job,
    JobAction,
    JobContact,
    JobSource,
    JobVariant,
    JobcenterReport,
    JobcenterReportItem,
    ProcessedMessage,
    Proof,
    SourceRun,
    SourceRunHistory,
    User,
    UserJob,
    UserSearchSettings,
)  # noqa: E402
from app.services.normalize import make_fingerprint  # noqa: E402
from app.services.time_utils import utc_now_naive  # noqa: E402


DEMO_USER_NAME = "Demo Candidate"
DEMO_CASE_ID = "DEMO-CASE-001"


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False)


def _database_name() -> str:
    try:
        return str(engine.url.database or "")
    except Exception:
        return ""


def _ensure_demo_database(allow_non_demo: bool) -> None:
    name = _database_name().lower()
    if allow_non_demo or "demo" in name or "careerflow" in name:
        return
    raise SystemExit(
        "Refusing to seed a non-demo database. "
        f"Current database is {name!r}. Use --allow-non-demo only for disposable local databases."
)


def _reset(db) -> None:
    for model in (
        JobcenterReportItem,
        JobcenterReport,
        Proof,
        ProcessedMessage,
        SourceRunHistory,
        SourceRun,
        FilterProfileChange,
        FilterProfile,
        CompanyAlias,
        CompanyProfile,
        CandidateProject,
        CandidateSkill,
        ApplicationDraft,
        ApplicationPipeline,
        Application,
        JobContact,
        JobAction,
        JobVariant,
        JobSource,
        UserJob,
        Job,
        UserSearchSettings,
        CandidateProfile,
        User,
    ):
        db.query(model).delete(synchronize_session=False)
    db.commit()


def _create_profile(db) -> tuple[User, CandidateProfile]:
    user = User(name=DEMO_USER_NAME, jobcenter_aktenzeichen=DEMO_CASE_ID, is_active=1)
    db.add(user)
    db.flush()

    profile = CandidateProfile(
        user_id=user.id,
        full_name=DEMO_USER_NAME,
        email="demo.candidate@example.com",
        phone="+49 30 000000",
        city="Berlin",
        links_text="https://github.com/example/career-flow\nhttps://linkedin.com/in/demo-candidate",
        preferred_work_mode="hybrid",
        jobcenter_aktenzeichen=DEMO_CASE_ID,
        profile_memory_json=_json(
            {
                "summary": "Backend-focused demo profile with Python, Java, PostgreSQL, and workflow automation experience.",
                "languages": ["German B2", "English B2"],
            }
        ),
        resume_builder_payload_json=_json(
            {
                "personal": {
                    "name": DEMO_USER_NAME,
                    "email": "demo.candidate@example.com",
                    "phone": "+49 30 000000",
                    "location": "Berlin",
                },
                "summary": "Backend developer profile focused on Python, Java, PostgreSQL, and reliable workflow systems.",
                "skills": ["Python", "Java", "PostgreSQL", "Flask", "SQLAlchemy", "Docker"],
            }
        ),
        resume_builder_revision=1,
    )
    db.add(profile)
    db.flush()

    for skill in ("Python", "Java", "PostgreSQL", "Flask", "SQLAlchemy", "Docker", "REST APIs"):
        db.add(CandidateSkill(profile_id=profile.id, skill_name=skill, level="have"))
    db.add(
        CandidateProject(
            profile_id=profile.id,
            title="CareerFlow demo project",
            summary_text="Local application workflow system with PostgreSQL persistence and service-layer boundaries.",
            stack_text="Python, Flask, SQLAlchemy, PostgreSQL, Jinja, pytest",
            result_text="Demonstrates structured job-search workflow, reporting, security baseline, and stats.",
            evidence_link="https://github.com/example/career-flow",
        )
    )

    db.add(
        UserSearchSettings(
            user_id=user.id,
            city="Berlin",
            radius_km=50,
            keywords="Python Backend, Java Backend, PostgreSQL",
            arbeitnow_city_targets_csv="Berlin, Potsdam",
            ba_it_100_enabled=1,
            enabled_sources_csv="ba,arbeitnow,jooble,kleinanzeigen,indeed_email,stepstone_email",
        )
    )
    db.commit()
    db.refresh(user)
    db.refresh(profile)
    return user, profile


def _job(
    *,
    source: str,
    suffix: str,
    title: str,
    company: str,
    city: str,
    score: float,
    first_seen_days: int,
    tags: list[str],
    remote: bool = False,
    enriched: bool = True,
) -> Job:
    now = utc_now_naive()
    full_text = (
        f"{company} sucht eine Person fuer {title}. "
        "Die Rolle umfasst Backend-Entwicklung, PostgreSQL, REST APIs, Tests und teamorientierte Zusammenarbeit."
        if enriched
        else ""
    )
    return Job(
        source=source,
        external_id=f"demo-{source}-{suffix}",
        fingerprint=make_fingerprint(company, title),
        title=title,
        company_name=company,
        company_city=city,
        company_site=f"https://{suffix}.example.com",
        location_text=f"{city}, Germany",
        country="DE",
        is_remote=1 if remote else 0,
        distance_km=12.0 if city == "Berlin" else 42.0,
        url=f"https://jobs.example.com/{suffix}",
        description_text=full_text or "Short demo vacancy text.",
        vacancy_full_text=full_text,
        enrichment_source="demo_seed" if enriched else None,
        enrichment_status="ok" if enriched else "missing",
        enriched_at=now - timedelta(days=max(1, first_seen_days - 1)) if enriched else None,
        salary_text="Optional salary range",
        source_meta_json=_json({"demo": True, "source": source}),
        language_guess="de",
        seniority_guess="mid",
        employment_type_guess="fulltime",
        tags_json=_json(tags),
        score=score,
        published_at=now - timedelta(days=first_seen_days + 2),
        first_seen_at=now - timedelta(days=first_seen_days),
        last_seen_at=now,
        relisted_count=0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )


def _create_jobs(db, user: User) -> list[Job]:
    specs = [
        ("ba", "nova-backend", "Backend Developer Python", "Nova Systems GmbH", "Berlin", 88, 6, ["python", "postgresql", "api"], False, True),
        ("arbeitnow", "lumen-java", "Java Backend Engineer", "Lumen Apps GmbH", "Potsdam", 76, 12, ["java", "spring", "sql"], True, True),
        ("jooble", "atlas-data", "Data Platform Developer", "Atlas Data GmbH", "Berlin", 69, 16, ["python", "etl", "postgresql"], False, False),
        ("kleinanzeigen", "pixel-tools", "Full Stack Developer", "Pixel Tools GmbH", "Leipzig", 61, 22, ["javascript", "python"], True, True),
        ("ba", "orbit-api", "API Integration Engineer", "Orbit Services GmbH", "Berlin", 81, 34, ["rest", "python", "docker"], False, True),
        ("arbeitnow", "greenops", "Junior Backend Developer", "GreenOps GmbH", "Hamburg", 58, 40, ["python", "linux"], True, True),
        ("ba", "cloudlane", "Cloud Backend Developer", "Cloudlane GmbH", "Berlin", 73, 49, ["cloud", "postgresql", "java"], False, True),
        ("jooble", "northwind", "Software Developer Backend", "Northwind Digital GmbH", "Munich", 66, 57, ["java", "api"], False, True),
        ("indeed_email", "signal-ops", "Platform Automation Engineer", "SignalOps GmbH", "Berlin", 84, 3, ["automation", "python", "ci"], True, True),
        ("stepstone_email", "rhein-code", "Backend Engineer API", "RheinCode GmbH", "Cologne", 64, 18, ["api", "java", "postgresql"], False, True),
        ("kleinanzeigen", "bytecraft", "Werkstudent Backend Tools", "ByteCraft UG", "Berlin", 52, 8, ["python", "tools"], True, False),
        ("ba", "solidbase", "PostgreSQL Application Developer", "SolidBase AG", "Dresden", 79, 27, ["postgresql", "sql", "backend"], False, True),
        ("ba", "craft-api", "Python API Developer", "Craft API GmbH", "Berlin", 86, 1, ["python", "api", "pytest"], False, True),
        ("arbeitnow", "metro-services", "Backend Developer Services", "Metro Services GmbH", "Berlin", 74, 2, ["java", "postgresql"], False, True),
        ("jooble", "queryworks", "SQL Backend Engineer", "QueryWorks GmbH", "Potsdam", 71, 3, ["sql", "python"], False, False),
        ("kleinanzeigen", "localstacker", "Flask Developer", "LocalStacker UG", "Berlin", 63, 4, ["flask", "python"], False, True),
        ("indeed_email", "mailflow", "Workflow Automation Developer", "Mailflow GmbH", "Berlin", 82, 5, ["automation", "python"], False, True),
        ("stepstone_email", "hansa-tech", "Java API Developer", "Hansa Tech GmbH", "Hamburg", 68, 6, ["java", "api"], False, True),
        ("ba", "dataharbor", "ETL Backend Developer", "DataHarbor GmbH", "Berlin", 77, 7, ["etl", "postgresql"], False, True),
        ("arbeitnow", "tiny-cloud", "Cloud Services Developer", "Tiny Cloud GmbH", "Leipzig", 59, 9, ["cloud", "docker"], False, True),
        ("jooble", "formsprint", "Application Backend Developer", "FormSprint GmbH", "Berlin", 66, 10, ["backend", "forms"], False, False),
        ("kleinanzeigen", "reportkit", "Reporting Tools Developer", "ReportKit GmbH", "Dresden", 62, 11, ["reporting", "sql"], False, True),
    ]
    jobs: list[Job] = []
    for spec in specs:
        row = _job(
            source=spec[0],
            suffix=spec[1],
            title=spec[2],
            company=spec[3],
            city=spec[4],
            score=spec[5],
            first_seen_days=spec[6],
            tags=spec[7],
            remote=spec[8],
            enriched=spec[9],
        )
        db.add(row)
        db.flush()
        db.add(UserJob(user_id=user.id, job_id=row.id, score=row.score, is_excluded=0))
        db.add(JobSource(job_id=row.id, source=row.source, external_id=row.external_id, url=row.url))
        jobs.append(row)
    db.commit()
    return jobs


def _create_workflow(db, user: User, jobs: list[Job]) -> None:
    now = utc_now_naive()
    pipeline_specs = [
        (jobs[0], "reviewed", "email", 5),
        (jobs[1], "draft_ready", "source_portal", 10),
        (jobs[2], "new", "source_portal", 15),
        (jobs[3], "skipped", "manual_other", 21),
        (jobs[4], "apply_in_progress", "company_site", 33),
        (jobs[6], "applied", "source_portal", 47),
        (jobs[8], "enriched", "email", 2),
        (jobs[9], "failed", "source_portal", 17),
        (jobs[10], "new", "manual_other", 7),
        (jobs[11], "draft_ready", "company_site", 26),
    ]
    for job, status, channel, age_days in pipeline_specs:
        db.add(
            ApplicationPipeline(
                user_id=user.id,
                job_id=job.id,
                status=status,
                priority=1 if status in {"reviewed", "apply_in_progress"} else 0,
                status_reason="Synthetic demo workflow state",
                created_by="demo_seed",
                apply_channel=channel,
                apply_channel_detail=channel.replace("_", " "),
                user_note="Synthetic demo item",
                created_at=now - timedelta(days=age_days + 2),
                updated_at=now - timedelta(days=age_days),
            )
        )

    for job in (jobs[0], jobs[1], jobs[4], jobs[11]):
        db.add(
            ApplicationDraft(
                user_id=user.id,
                job_id=job.id,
                resume_text=f"{DEMO_USER_NAME}\nBackend Developer\nSkills: Python, Java, PostgreSQL\nTarget role: {job.title}",
                letter_text=f"Sehr geehrte Damen und Herren,\n\nich bewerbe mich als {job.title} bei {job.company_name}.\n\nMit freundlichen Gruessen\n{DEMO_USER_NAME}",
                last_generated_at=now - timedelta(days=3),
                last_reviewed_at=now - timedelta(days=2) if job == jobs[0] else None,
                created_at=now - timedelta(days=4),
                updated_at=now - timedelta(days=2),
            )
        )

    applications = [
        (jobs[0], 4, "reply", 4, "email", "talent@example.com"),
        (jobs[4], 3, None, 31, "company_site", "career portal"),
        (jobs[6], 3, "interview", 46, "source_portal", "ba"),
        (jobs[7], 3, "rejected", 55, "source_portal", "jooble"),
        (jobs[8], 4, "offer", 2, "email", "hiring@signalops.example"),
        (jobs[9], 3, "", 14, "source_portal", "stepstone"),
    ]
    for job, art, result, applied_days, channel, detail in applications:
        app = Application(
            user_id=user.id,
            job_id=job.id,
            bewerbungsdatum=now - timedelta(days=applied_days),
            unternehmen_name=job.company_name,
            unternehmen_city=job.company_city,
            stellenbeschreibung_title=job.title,
            art_der_bewerbung=art,
            ergebnis=result,
            ergebnis_datum=(now - timedelta(days=max(1, applied_days - 2))) if result else None,
            ansprechpartner_name="Demo Recruiter",
            ansprechpartner_kontakt=detail,
            quelle=job.source,
            link=job.url,
            notiz="Synthetic demo application",
            apply_channel=channel,
            apply_channel_detail=detail,
            user_note="Seeded demo application",
        )
        db.add(app)
        db.flush()
        db.add(JobAction(user_id=user.id, job_id=job.id, action_type="applied", action_at=app.bewerbungsdatum))
        if result == "reply":
            db.add(JobAction(user_id=user.id, job_id=job.id, action_type="reply", action_at=now - timedelta(days=2)))
        if result == "interview":
            db.add(JobAction(user_id=user.id, job_id=job.id, action_type="interview", action_at=now - timedelta(days=40)))
        if result == "rejected":
            db.add(JobAction(user_id=user.id, job_id=job.id, action_type="rejected", action_at=now - timedelta(days=50)))
        db.add(
            JobContact(
                user_id=user.id,
                job_id=job.id,
                name="Demo Recruiter",
                email=detail if "@" in detail else "",
                phone="",
                source="demo_seed",
                updated_at=now - timedelta(days=applied_days),
            )
        )
    db.commit()


def _create_source_history(db, user: User) -> None:
    now = utc_now_naive()
    for source, fetched, created in (
        ("ba", 24, 8),
        ("arbeitnow", 12, 4),
        ("jooble", 18, 3),
        ("kleinanzeigen", 9, 2),
        ("indeed_email", 6, 2),
        ("stepstone_email", 7, 2),
    ):
        db.add(SourceRun(source=source, last_run_at=now - timedelta(hours=2), last_success_at=now - timedelta(hours=2), cursor_json=_json({"demo": True})))
        db.add(
            SourceRunHistory(
                user_id=user.id,
                source=source,
                started_at=now - timedelta(hours=3),
                finished_at=now - timedelta(hours=2),
                ok=1,
                fetched=fetched,
                created=created,
                updated=max(0, fetched - created - 2),
                skipped=2,
                errors=0,
                params_json=_json({"demo": True}),
            )
        )
    db.commit()


def seed_demo_data(*, reset: bool, allow_non_demo: bool) -> None:
    _ensure_demo_database(allow_non_demo)
    with engine.begin() as conn:
        conn.execute(text("SELECT 1"))
    db = SessionLocal()
    try:
        if reset:
            _reset(db)
        user, _profile = _create_profile(db)
        jobs = _create_jobs(db, user)
        _create_workflow(db, user, jobs)
        _create_source_history(db, user)
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed a synthetic CareerFlow demo dataset.")
    parser.add_argument("--reset", action="store_true", help="Clear demo database tables before seeding.")
    parser.add_argument(
        "--allow-non-demo",
        action="store_true",
        help="Allow seeding a database whose name does not contain 'demo' or 'careerflow'.",
    )
    args = parser.parse_args()
    seed_demo_data(reset=bool(args.reset), allow_non_demo=bool(args.allow_non_demo or os.getenv("CAREERFLOW_DEMO_SEED_ALLOW") == "1"))
    print(f"Seeded CareerFlow demo data in database {_database_name()!r}.")


if __name__ == "__main__":
    main()
