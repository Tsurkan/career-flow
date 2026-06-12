# CareerFlow

CareerFlow is a local, PostgreSQL-backed web application for managing a structured job-search workflow: vacancy intake, triage, application pipeline, resume and cover-letter drafts, activity reports, and decision-support statistics.

## Highlights

- Vacancy ingestion from multiple sources, with source status visibility and diagnostics.
- Pipeline workflow for triage, enrichment, draft preparation, review, manual application confirmation, and reporting.
- Resume Builder and Draft Workbench for structured resume and cover-letter generation.
- PDF export paths for resumes, cover letters, and application activity reports.
- Profile and document vault flows with guarded upload handling.
- Statistics dashboard for funnel, source efficiency, channel conversion, stuck stages, quality gaps, and trends.
- PostgreSQL-only runtime persistence with Alembic migrations.
- Security baseline with optional Basic Auth, CSRF protection, security headers, cookie settings, and upload/request limits.
- Focused tests for services, routes, document workflows, pipeline behavior, security, ingestion, and stats.

## UI Language

The current UI text is primarily Russian. User-facing strings are centralized through the i18n layer, so English or German UI translations can be added without changing the core architecture.

## Screenshots

The screenshots below use the synthetic `careerflow_demo` dataset.

<table>
  <tr>
    <td><strong>Vacancy discovery feed</strong><br><img src="assets/screenshots/01-jobs.png" alt="Vacancy discovery feed" width="100%"></td>
    <td><strong>Application pipeline</strong><br><img src="assets/screenshots/02-pipeline.png" alt="Application pipeline" width="100%"></td>
  </tr>
  <tr>
    <td><strong>Resume Builder</strong><br><img src="assets/screenshots/03-resume-builder.png" alt="Resume Builder" width="100%"></td>
    <td><strong>Statistics dashboard</strong><br><img src="assets/screenshots/04-stats.png" alt="Statistics dashboard" width="100%"></td>
  </tr>
  <tr>
    <td><strong>Application reports</strong><br><img src="assets/screenshots/05-reports.png" alt="Application reports" width="100%"></td>
    <td><strong>Waiting applications board</strong><br><img src="assets/screenshots/06-waiting.png" alt="Waiting applications board" width="100%"></td>
  </tr>
  <tr>
    <td><strong>Candidate profile</strong><br><img src="assets/screenshots/07-profile.png" alt="Candidate profile" width="100%"></td>
    <td><strong>Processed applications archive</strong><br><img src="assets/screenshots/08-processed.png" alt="Processed applications archive" width="100%"></td>
  </tr>
</table>

## Architecture

The application follows a thin-route, service-oriented structure:

- `app/main.py`: Flask app bootstrap and route registration.
- `app/web/routes/*`: HTTP transport and route wiring.
- `app/services/*`: business logic, orchestration, scoring, ingestion, draft workflow, reporting, and statistics.
- `app/models.py`: SQLAlchemy models and workflow status constants.
- `app/db.py`: engine, session, and database bootstrap.
- `app/web/templates/*`: server-rendered Jinja UI.
- `app/web/static/*`: page-specific browser behavior.
- `migrations/*`: Alembic database migrations.
- `tests/*`: regression, route, service, security, and workflow coverage.

Core engineering rules:

- PostgreSQL is the only runtime source of truth.
- Runtime behavior is user-scoped by default.
- HTTP routes stay thin; reusable behavior belongs in `app/services/*`.
- One behavior should have one implementation path.
- Generated documents and application state remain explicit and reviewable.
- Expensive workflows should have limits, timeouts, or bounded query windows.

## Tech Stack

- Python
- Flask
- SQLAlchemy
- Alembic
- PostgreSQL
- Jinja
- ReportLab / WeasyPrint PDF flows
- pytest
- Ruff
- import-linter

## Local Setup

Prerequisites:

- Python 3.14
- Docker with Docker Compose
- Windows PowerShell for the included helper scripts

For local development:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
.\scripts\start_postgres.ps1
.\scripts\run_app_with_postgres.ps1
```

Open:

```text
http://127.0.0.1:8000/
```

Run migrations when needed:

```powershell
alembic upgrade head
```

## Demo Dataset

For screenshots or portfolio review, create a separate synthetic demo database in the existing local PostgreSQL container:

```powershell
.\scripts\prepare_demo_database.ps1
```

This creates and seeds `careerflow_demo` without touching the default local database. The seeded data is synthetic and uses demo companies, `example.com` contacts, and demo identifiers.

After seeding, follow the command printed by the script to run the app against the demo database.

## Configuration

Copy `.env.example` to `.env` and adjust local values. Important settings include:

- `JOBHUNT_DATABASE_URL`: PostgreSQL SQLAlchemy URL.
- `JOBHUNT_SECURITY_MODE`: `local` or `protected`.
- `JOBHUNT_CSRF_ENABLED`: enable CSRF checks for mutating requests.
- `JOBHUNT_BASIC_AUTH_USERNAME` / `JOBHUNT_BASIC_AUTH_PASSWORD`: optional protected-mode Basic Auth.
- `JOOBLE_API_KEY`: optional source credential.

The environment variable prefix is still `JOBHUNT_` because it is part of the current application configuration surface. The local Docker/PostgreSQL examples use the public project name: `careerflow`.

## Quality Checks

Common local checks:

```powershell
python -m ruff check app tests
python scripts/check_docs_refs.py
python -m pytest -q tests\test_smoke_routes.py
python -m pytest -q tests\test_stats_service.py
```

Full regression:

```powershell
python -m pytest -q
```

Additional project gates used during development include import contracts, dependency checks, type baseline checks, coverage, PostgreSQL migration smoke tests, and a small performance benchmark artifact.

## License

MIT License. See `LICENSE`.
