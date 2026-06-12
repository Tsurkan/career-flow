import re
from io import BytesIO

import pytest
from pypdf import PdfReader
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.services.application_pipeline import add_job_to_pipeline
from app.services.pdf_quality import analyze_pdf_render_bytes
from app.services.resume_pdf_export import render_resume_pdf_result
from app.services.user_context import get_active_user, get_or_create_profile_for_user
import app.web.routes.applications_drafts as drafts_routes
import app.web.routes.jobs as jobs_routes
from tests.db_testkit import build_test_sessionmaker
from tests.test_application_drafts_routes import (
    _insert_job,
    _sample_llm_review_json,
    _seed_resume_builder,
)


def _normalize_pdf_lines(lines: list[str]) -> list[str]:
    normalized = [str(line or "").strip() for line in lines if str(line or "").strip()]
    if len(normalized) < 2:
        return normalized
    first = normalized[0]
    second = normalized[1]
    # pypdf can split ATS header "name + role" into two lines depending on renderer/runtime.
    # Keep snapshot stable by canonicalizing this specific variance.
    if ":" not in first and ":" not in second and not first.startswith("-") and not second.startswith("-"):
        return [f"{first}{second}", *normalized[2:]]
    return normalized


def _pdf_snapshot_payload(pdf_bytes: bytes) -> dict:
    reader = PdfReader(BytesIO(pdf_bytes))
    pages = reader.pages
    extracted_lines: list[str] = []
    for page in pages:
        text = page.extract_text() or ""
        for line in text.splitlines():
            clean = re.sub(r"\s+", " ", str(line or "").strip())
            if clean:
                extracted_lines.append(clean)
    extracted_lines = _normalize_pdf_lines(extracted_lines)
    normalized_text = "\n".join(extracted_lines)
    return {
        "page_count": len(pages),
        "non_empty_line_count": len(extracted_lines),
        "normalized_text": normalized_text,
    }


@pytest.fixture()
def drafts_client(monkeypatch):
    _engine, Session = build_test_sessionmaker()
    monkeypatch.setattr(drafts_routes, "SessionLocal", Session)
    monkeypatch.setattr(jobs_routes, "SessionLocal", Session)

    db = Session()
    try:
        active_user = get_active_user(db)
        profile = get_or_create_profile_for_user(db, active_user)
        profile.full_name = "Draft Route User"
        profile.email = "draft-route@example.com"
        db.commit()
        db.refresh(profile)
        _seed_resume_builder(db, profile)
    finally:
        db.close()

    return {
        "client": app.test_client(),
        "Session": Session,
    }


def _prepare_resume_export(*, Session: sessionmaker, client):
    db = Session()
    try:
        job = _insert_job(db, title="Python Engineer")
        add_job_to_pipeline(db, job.id, created_by="test")
        job_id = job.id
    finally:
        db.close()

    headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
    create_resp = client.post(f"/applications/drafts/{job_id}/create", data={}, headers=headers)
    assert create_resp.status_code == 200
    llm_resp = client.post(
        f"/applications/drafts/{job_id}/llm-review",
        data={"response_text": _sample_llm_review_json()},
        headers=headers,
    )
    assert llm_resp.status_code == 200
    return job_id


@pytest.mark.drafts
def test_export_resume_pdf_ats_snapshot(drafts_client, data_regression):
    client = drafts_client["client"]
    Session = drafts_client["Session"]
    job_id = _prepare_resume_export(Session=Session, client=client)

    resp = client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=ats")
    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.headers.get("X-JobHunt-PDF-Style") == "ats"
    assert int(resp.headers.get("X-JobHunt-PDF-Rendered-Pages") or 0) >= 1
    assert resp.headers.get("X-JobHunt-PDF-Ready") == "1"

    payload = _pdf_snapshot_payload(resp.data)
    text = payload["normalized_text"]
    expected_order = [
        "Draft Route User",
        "Senior Python Backend Engineer",
        "E-Mail",
        "Profil",
        "Kenntnisse",
        "Berufserfahrung",
        "Sprachen",
    ]
    positions = [text.index(label) for label in expected_order]
    assert positions == sorted(positions)
    render_quality = analyze_pdf_render_bytes(resp.data)
    assert render_quality["ok"]
    assert render_quality["first_page_width"] > 0
    assert render_quality["first_page_height"] > 0
    assert render_quality["first_page_nonwhite_ratio"] > 0.001

    payload["style"] = "ats"
    data_regression.check(payload)


@pytest.mark.drafts
def test_export_resume_pdf_rejects_unsupported_style(drafts_client):
    client = drafts_client["client"]
    Session = drafts_client["Session"]
    job_id = _prepare_resume_export(Session=Session, client=client)

    resp = client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=modern")
    assert resp.status_code == 400
    assert "Unsupported resume PDF style" in resp.get_data(as_text=True)


@pytest.mark.drafts
def test_export_resume_pdf_ats_renders_course_items(drafts_client):
    _ = drafts_client
    with app.app_context():
        result = render_resume_pdf_result(
            model={
                "name": "Draft Route User",
                "role": "Backend Engineer",
                "ats_contact_items": ["Standort: Berlin"],
                "ordered_blocks": [
                    {
                        "section": "courses",
                        "title": "Zertifikate und Kurse",
                        "kind": "list",
                        "course_items": [
                            {"line1": "2022 Udemy", "line2": "Java von Null zum ersten Job"}
                        ],
                    }
                ],
            },
            title="Draft Route User",
            style="ats",
        )
    payload = _pdf_snapshot_payload(bytes(result.get("content") or b""))
    assert "Zertifikate und Kurse" in payload["normalized_text"]
    assert "2022 Udemy" in payload["normalized_text"]
    assert "Java von Null zum ersten Job" in payload["normalized_text"]


@pytest.mark.drafts
@pytest.mark.parametrize(
    ("case_id", "model", "expected_order"),
    [
        (
            "906",
            {
                "name": "Reference Candidate",
                "role": "Java Backend Entwickler",
                "ats_contact_items": ["E-Mail: reference@example.com", "Standort: Bensheim"],
                "ordered_blocks": [
                    {
                        "section": "profile",
                        "title": "Profil",
                        "kind": "paragraph",
                        "paragraph_text": "Backend-Entwickler mit Java, Spring Boot und REST APIs.",
                    },
                    {
                        "section": "experience",
                        "title": "Berufserfahrung",
                        "kind": "timeline",
                        "timeline_items": [
                            {
                                "date": "2022 - 2024",
                                "title": "Backend Developer",
                                "subtitle": "Example Systems",
                                "bullets": [
                                    "Entwicklung von REST-Schnittstellen mit Java und PostgreSQL.",
                                    "Wartung produktionsnaher Services mit Tests und Dokumentation.",
                                ],
                            }
                        ],
                    },
                    {
                        "section": "skills",
                        "title": "Kenntnisse",
                        "kind": "paragraph",
                        "paragraph_text": "Java | Spring Boot | PostgreSQL | REST APIs | Git",
                    },
                    {
                        "section": "languages",
                        "title": "Sprachen",
                        "kind": "languages",
                        "language_items": [{"name": "Deutsch", "level": "B1"}],
                    },
                ],
            },
            ["Reference Candidate", "Java Backend Entwickler", "Profil", "Kenntnisse", "Berufserfahrung", "Sprachen"],
        ),
        (
            "635",
            {
                "name": "Reference Candidate",
                "role": "Webentwickler Junior",
                "ats_contact_items": ["E-Mail: reference@example.com", "Standort: Bensheim"],
                "ordered_blocks": [
                    {
                        "section": "profile",
                        "title": "Profil",
                        "kind": "paragraph",
                        "paragraph_text": "Webentwickler mit JavaScript, PHP und praktischer Backend-Erfahrung.",
                    },
                    {
                        "section": "projects",
                        "title": "Projekte",
                        "kind": "timeline",
                        "timeline_items": [
                            {
                                "date": "2024",
                                "title": "Bewerbungsplattform",
                                "subtitle": "Portfolio",
                                "bullets": [
                                    "Umsetzung servergerenderter Workflows mit Flask und PostgreSQL.",
                                    "Strukturierte PDF-Exporte mit prüfbarer Textausgabe.",
                                ],
                            }
                        ],
                    },
                    {
                        "section": "skills",
                        "title": "Kenntnisse",
                        "kind": "paragraph",
                        "paragraph_text": "JavaScript | PHP | Python | HTML | CSS | SQL",
                    },
                    {
                        "section": "courses",
                        "title": "Zertifikate und Kurse",
                        "kind": "list",
                        "course_items": [{"line1": "2023 Webentwicklung", "line2": "HTML, CSS und JavaScript"}],
                    },
                ],
            },
            ["Reference Candidate", "Webentwickler Junior", "Profil", "Kenntnisse", "Projekte", "Zertifikate und Kurse"],
        ),
    ],
)
def test_representative_resume_pdf_keeps_canonical_sections(case_id, model, expected_order):
    with app.app_context():
        result = render_resume_pdf_result(model=model, title=f"Reference {case_id}", style="ats")

    content = bytes(result.get("content") or b"")
    payload = _pdf_snapshot_payload(content)
    text = payload["normalized_text"]
    positions = [text.index(label) for label in expected_order]
    assert positions == sorted(positions)
    assert payload["page_count"] >= 1
    assert payload["non_empty_line_count"] >= 8

    render_quality = analyze_pdf_render_bytes(content)
    assert render_quality["ok"]
    assert render_quality["first_page_width"] > 0
    assert render_quality["first_page_height"] > 0
    assert render_quality["first_page_nonwhite_ratio"] > 0.001
