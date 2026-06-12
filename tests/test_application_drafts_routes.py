import json
import re
import unittest
from io import BytesIO

from pypdf import PdfReader

from app.main import app
from app.models import ApplicationDraft, CandidateDocument, CandidateProfile, Job, JobContact, User, UserJob
from app.services.application_pipeline import add_job_to_pipeline
from app.services.ingest_runtime_context import (
    get_current_ingest_user_id,
    reset_current_ingest_user_id,
    set_current_ingest_user_id,
)
from app.services.normalize import make_fingerprint
from app.services.resume_builder import load_builder_payload, save_builder_payload
from app.services.resume_view_render import build_resume_view_state, render_resume_view_html
from app.services.time_utils import utc_now_naive
from app.services.user_context import SESSION_ACTIVE_USER_KEY
import app.web.routes.applications_drafts as drafts_routes
import app.web.routes.jobs as jobs_routes
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile
from tests.frontend_contract_helpers import ROOT, dataset_key_to_attr, js_call_args


def _ensure_user(db, user_id: int) -> None:
    row = db.query(User).filter(User.id == int(user_id)).first()
    if row is not None:
        return
    db.add(
        User(
            id=int(user_id),
            name=f"User {int(user_id)}",
            jobcenter_aktenzeichen=f"AZ-{int(user_id)}",
            is_active=1 if int(user_id) == 1 else 0,
        )
    )
    db.commit()


def _insert_job(
    db,
    *,
    title: str = "Backend Engineer",
    source: str = "ba",
    vacancy_text: str = "",
    assign: bool = True,
    user_id: int | None = None,
) -> Job:
    now = utc_now_naive()
    company = f"ACME {source}"
    city = "Berlin"
    fp = make_fingerprint(company, title)
    job = Job(
        source=source,
        external_id=f"ext-{source}-{title.lower().replace(' ', '-')}",
        fingerprint=fp,
        title=title,
        company_name=company,
        company_city=city,
        company_site=None,
        location_text=city,
        country="DE",
        is_remote=0,
        distance_km=None,
        url="https://example.org/job/1",
        description_text=vacancy_text or "Python backend API platform reliability Linux Docker",
        description_html=None,
        salary_text=None,
        source_meta_json=None,
        language_guess="de",
        seniority_guess="mid",
        employment_type_guess=None,
        tags_json=None,
        score=10.0,
        published_at=now,
        first_seen_at=now,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    if assign:
        assigned_user_id = int(user_id or get_current_ingest_user_id() or 1)
        _ensure_user(db, assigned_user_id)
        db.add(UserJob(user_id=assigned_user_id, job_id=int(job.id), score=10.0, is_excluded=0))
        db.commit()
    return job


def _seed_resume_builder(db, profile: CandidateProfile) -> None:
    save_builder_payload(
        profile,
        {
            "version": 1,
            "blocks": [
                {
                    "id": "personal-1",
                    "section": "personal",
                    "title": "Persoenliche Daten",
                    "kind": "personal",
                    "items": [
                        {"key": "name", "label": "Name", "value": profile.full_name},
                        {"key": "email", "label": "E-Mail-Adresse", "value": profile.email},
                    ],
                },
                {
                    "id": "profile-1",
                    "section": "profile",
                    "title": "Persoenliches Profil",
                    "kind": "paragraph",
                    "items": ["Backend Engineer mit Fokus auf APIs und Automatisierung."],
                },
                {
                    "id": "experience-1",
                    "section": "experience",
                    "title": "Meine Erfahrungen",
                    "kind": "timeline",
                    "items": [
                        {
                            "id": "exp-1",
                            "date": "2021 - 2024",
                            "title": "Backend Engineer",
                            "subtitle": "ACME",
                            "bullets": [
                                "Implemented APIs",
                                "Worked with PostgreSQL and Docker",
                            ],
                        }
                    ],
                },
            ],
        },
        db=db,
    )
    db.commit()


def _sample_llm_review_json() -> str:
    payload = {
        "schema_version": "llm_prompt_contract_v1",
        "resume_output": {
            "headline": "Senior Python Backend Engineer",
            "personal_data": ["Standort: Berlin"],
            "summary": [
                "Senior Python Backend Engineer mit Fokus auf APIs, saubere Services und produktionsnahe Automatisierung."
            ],
            "skills": ["Python", "FastAPI", "Docker", "Git"],
            "experience": [
                {
                    "date": "2021 - 2024",
                    "title": "Backend Engineer",
                    "subtitle": "ACME",
                    "bullets": [
                        "Entwicklung und Betrieb von Backend-Services mit Python.",
                        "Zusammenarbeit mit Produkt und Technik bei neuen Features."
                    ],
                }
            ],
            "projects": [],
            "education": [],
            "languages": ["Deutsch B2", "Englisch C1"],
            "soft_skills": ["Klare Kommunikation"],
            "courses_certificates": [],
            "links": ["GitHub: https://github.com/example"],
        },
        "letter_output": {
            "opening": ["mit großem Interesse habe ich Ihre Ausschreibung gelesen."],
            "body_fit": ["Mein Backend-Fokus passt gut zu Ihrer Rolle."],
            "body_gap": ["Wo Themen darüber hinausgehen, bleibe ich bewusst bei belegbaren Aussagen."],
            "closing": ["Gerne erläutere ich meine Motivation und Erfahrung persönlich."],
        },
        "blocked_claims": [
            {"subject_key": "kubernetes", "short_label": "Kubernetes", "reason": "nicht im Profil belegt"}
        ],
        "questions": [
            {
                "id": "linux_depth",
                "short_label": "Linux",
                "subject_key": "linux",
                "question": "Wie stark ist deine praktische Linux-Erfahrung?",
                "block": "experience",
                "target_slot": "resume.skills",
                "target_slot_letter": "letter.body_fit",
                "answer_type": "single_choice",
                "save_to_profile": True,
                "options": [
                    {
                        "value": "none",
                        "label": "Нет",
                        "resume_snippets": [{"action": "nothing", "target_slot": "resume.skills", "text": ""}],
                        "letter_snippets": [{"action": "nothing", "target_slot": "letter.body_fit", "text": ""}],
                    },
                    {
                        "value": "basic",
                        "label": "Базово",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Linux-Grundkenntnisse"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Linux-Grundkenntnisse bringe ich ebenfalls mit."}],
                    },
                    {
                        "value": "work",
                        "label": "В работе",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Linux"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Praktische Linux-Erfahrung aus dem Arbeitskontext bringe ich mit."}],
                    },
                ],
            }
        ],
        "documents_plan": [
            {"subject_key": "cv", "short_label": "Lebenslauf", "required": True, "detail": ""},
            {"subject_key": "cover_letter", "short_label": "Anschreiben", "required": True, "detail": ""},
            {"subject_key": "zeugnis", "short_label": "Zeugnisse", "required": True, "detail": ""},
            {"subject_key": "certificate", "short_label": "Zertifikate", "required": False, "detail": ""},
        ],
        "growth_plan": [
            {"type": "technology", "subject_key": "kubernetes", "short_label": "Kubernetes", "detail": "Für ähnliche Rollen ausbauen."},
            {"type": "certificate", "subject_key": "aws_cert", "short_label": "AWS-Zertifikat", "detail": "Kann Cloud-Gaps glaubhaft schließen."},
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


class ApplicationDraftRoutesTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self.original_drafts_session_local = drafts_routes.SessionLocal
        self.original_jobs_session_local = jobs_routes.SessionLocal
        self.ingest_user_tokens = []
        drafts_routes.SessionLocal = self.Session
        jobs_routes.SessionLocal = self.Session

        db = self.Session()
        try:
            user, profile = create_test_user_profile(
                db,
                full_name="Draft Route User",
                email="draft-route@example.com",
            )
            self.profile_id = profile.id
            self.active_user_id = int(user.id)
            _seed_resume_builder(db, profile)
            self.ingest_user_tokens.append(set_current_ingest_user_id(self.active_user_id))
        finally:
            db.close()
        with self.client.session_transaction() as session:
            session[SESSION_ACTIVE_USER_KEY] = self.active_user_id

    def tearDown(self):
        while self.ingest_user_tokens:
            reset_current_ingest_user_id(self.ingest_user_tokens.pop())
        drafts_routes.SessionLocal = self.original_drafts_session_local
        jobs_routes.SessionLocal = self.original_jobs_session_local
        self.engine.dispose()

    def _json_headers(self):
        return {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        }

    def test_resume_view_renders_plain_current_text(self):
        html = render_resume_view_html("Line A\nLine B changed\nLine C new\n")
        self.assertIn("Line B changed", html)
        self.assertNotIn("resume-diff-change", html)

    def test_manual_resume_save_shows_manual_highlight_in_view(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "resume", "text": "First manual version"},
            headers=self._json_headers(),
        )
        resp = self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "resume", "text": "Second manual version"},
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        draft_payload = resp.get_json()["draft"]
        resume_html = str((draft_payload.get("fragments") or {}).get("resume_view_html") or "")
        self.assertNotIn("resume-inline-change", resume_html)
        self.assertIn("resume-inline-manual-change", resume_html)
        self.assertIn("Предыдущее сохранение: First manual version", resume_html)

    def test_manual_resume_highlight_disappears_when_text_returns_to_generated_version(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        llm_resp = self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        generated_resume_text = llm_resp.get_json()["draft"]["resume_text"]
        self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "resume", "text": "Temporary manual version"},
            headers=self._json_headers(),
        )
        resp = self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "resume", "text": generated_resume_text},
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        resume_html = str((resp.get_json()["draft"].get("fragments") or {}).get("resume_view_html") or "")
        self.assertNotIn("resume-inline-manual-change", resume_html)
        self.assertNotIn("Синим подсвечены ручные изменения", resume_html)

    def test_save_llm_review_generates_resume_and_letter(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        resp = self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertTrue(payload["parse_ok"])
        draft_payload = payload["draft"]
        self.assertIn("Senior Python Backend Engineer", draft_payload["resume_text"])
        self.assertIn("Sehr geehrte Damen und Herren,", draft_payload["letter_text"])
        self.assertIn("mit großem Interesse", draft_payload["letter_text"])
        self.assertIn("Mit freundlichen Grüßen", draft_payload["letter_text"])
        self.assertIn("Draft Route User", draft_payload["letter_text"])
        self.assertTrue(draft_payload["llm_review"]["parse_ok"])
        self.assertIn(
            "resume-inline-change",
            str((draft_payload.get("fragments") or {}).get("resume_view_html") or ""),
        )

    def test_review_json_returns_job_detail_redirect_url(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )

        resp = self.client.post(
            f"/applications/drafts/{job_id}/review",
            data={"section": "resume"},
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload["status"], "reviewed")
        self.assertEqual(payload["redirect_url"], f"/jobs/{job_id}")

    def test_review_without_next_redirects_to_job_detail(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )

        resp = self.client.post(
            f"/applications/drafts/{job_id}/review",
            data={"section": "resume"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue((resp.headers.get("Location") or "").endswith(f"/jobs/{job_id}"))

    def test_workbench_backfills_resume_diff_for_existing_generated_draft(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )

        db = self.Session()
        try:
            draft = db.query(ApplicationDraft).filter(ApplicationDraft.job_id == job_id).first()
            assert draft is not None
            draft.resume_diff_json = None
            db.commit()
        finally:
            db.close()

        resp = self.client.get(f"/applications/drafts/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode("utf-8")
        self.assertIn("resume-inline-change", html)

        db = self.Session()
        try:
            draft = db.query(ApplicationDraft).filter(ApplicationDraft.job_id == job_id).first()
            assert draft is not None
            self.assertTrue((draft.resume_diff_json or "").strip())
            self.assertTrue((draft.resume_export_model_json or "").strip())
        finally:
            db.close()

    def test_action_center_shows_ats_preflight_warnings(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={
                "section": "resume",
                "text": (
                    "Persoenliche Daten\n"
                    "- E-Mail: draft-route@example.com\n"
                    "- Standort: Berlin\n\n"
                    "Persoenliches Profil\n"
                    "Kurzprofil ohne Skill- und Experience-Block.\n"
                ),
            },
            headers=self._json_headers(),
        )

        resp = self.client.get(f"/applications/drafts/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("ATS preflight", html)
        self.assertIn("ATS resume has no experience or project timeline section.", html)
        self.assertIn("ATS resume has no skills section.", html)

    def test_action_center_shows_submit_readiness_before_apply(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )

        resp = self.client.get(f"/applications/drafts/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Готовность к отправке", html)
        self.assertIn("Финальная отправка ещё не открыта.", html)
        self.assertIn("Missing required documents:", html)
        self.assertIn("zeugnis", html)

    def test_resume_view_highlights_added_builder_timeline_bullets(self):
        current_text = (
            "Meine Erfahrungen\n"
            "2024 | Platform Engineer | Example GmbH\n"
            "- Built ATS-friendly PDF export.\n"
        )
        resume_diff = {
            "sections": [
                {
                    "key": "experience",
                    "kind": "timeline",
                    "status": "added",
                    "changed_count": 2,
                    "entries": [
                        {
                            "status": "added",
                            "old_row": {},
                            "new_row": {
                                "date": "2024",
                                "title": "Platform Engineer",
                                "subtitle": "Example GmbH",
                                "bullets": ["Built ATS-friendly PDF export."],
                            },
                        }
                    ],
                }
            ]
        }

        state = build_resume_view_state(current_text, resume_diff=resume_diff)

        self.assertTrue(state["has_builder_highlights"])
        self.assertIn("resume-inline-change", state["html"])
        self.assertIn("Built ATS-friendly PDF export.", state["html"])

    def test_action_answer_autoregenerates_resume(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        resp = self.client.post(
            f"/applications/drafts/{job_id}/action-decision",
            data={
                "action_key": "linux_depth",
                "kind": "term",
                "text": "Linux",
                "status": "work",
                "question_id": "linux_depth",
                "subject_key": "linux",
                "save_to_profile": "1",
            },
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertTrue(payload["auto_regenerated"])
        self.assertIn("Linux", payload["draft"]["resume_text"])
        self.assertIn("Praktische Linux-Erfahrung", payload["draft"]["letter_text"])
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            builder_payload = load_builder_payload(profile, db=db)
            skill_items = [
                str(item or "")
                for block in (builder_payload or {}).get("blocks", [])
                if isinstance(block, dict) and block.get("section") == "skills"
                for item in (block.get("items") or [])
            ]
            self.assertNotIn("Linux", skill_items)
        finally:
            db.close()

    def test_action_can_explicitly_promote_term_to_resume_builder(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        resp = self.client.post(
            f"/applications/drafts/{job_id}/action-decision",
            data={
                "action_key": "linux_depth",
                "kind": "term",
                "text": "Linux",
                "status": "builder",
                "question_id": "linux_depth",
                "subject_key": "linux",
                "save_to_profile": "1",
            },
            headers=self._json_headers(),
        )

        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertFalse(payload["auto_regenerated"])
        self.assertTrue(payload["promoted_to_builder"])
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            builder_payload = load_builder_payload(profile, db=db)
            skill_items = [
                str(item or "")
                for block in (builder_payload or {}).get("blocks", [])
                if isinstance(block, dict) and block.get("section") == "skills"
                for item in (block.get("items") or [])
            ]
            self.assertIn("Linux", skill_items)
        finally:
            db.close()

    def test_export_resume_pdf_rejects_unsupported_style(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )

        resp = self.client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=modern")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Unsupported resume PDF style", resp.get_data(as_text=True))

        head_resp = self.client.head(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=ats")
        self.assertEqual(head_resp.status_code, 200)
        self.assertEqual(b"", head_resp.data)
        self.assertEqual("1", head_resp.headers.get("X-JobHunt-PDF-Ready"))
        self.assertEqual("nosniff", head_resp.headers.get("X-Content-Type-Options"))
        self.assertGreaterEqual(int(head_resp.headers.get("X-JobHunt-PDF-Pages") or 0), 1)

    def test_export_letter_pdf_uses_weasyprint_template_and_current_saved_letter_text(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            db.add(
                JobContact(
                    job_id=job.id,
                    user_id=self.active_user_id,
                    name="Maria Schmidt",
                    email="maria.schmidt@example.org",
                )
            )
            db.commit()
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        edited_letter = (
            "Sehr geehrte Damen und Herren,\n\n"
            "Edited letter source-of-truth sentinel opening.\n\n"
            "Edited letter source-of-truth sentinel body with PostgreSQL.\n\n"
            "Mit freundlichen Grüßen\n"
            "Draft Route User"
        )
        save_resp = self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "letter", "text": edited_letter},
            headers=self._json_headers(),
        )
        self.assertEqual(save_resp.status_code, 200)

        resp = self.client.get(f"/applications/drafts/{job_id}/export.pdf?section=letter&style=ats")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "application/pdf")
        self.assertIn('filename="Anschreiben_Draft_Route_User_ACME_', resp.headers.get("Content-Disposition") or "")
        self.assertEqual("weasyprint", resp.headers.get("X-JobHunt-PDF-Renderer"))
        self.assertEqual("ats", resp.headers.get("X-JobHunt-PDF-Style"))
        self.assertEqual("1", resp.headers.get("X-JobHunt-PDF-Ready"))
        self.assertGreaterEqual(int(resp.headers.get("X-JobHunt-PDF-Pages") or 0), 1)
        self.assertGreater(int(resp.headers.get("X-JobHunt-PDF-Text-Chars") or 0), 120)

        extracted = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(resp.data)).pages)
        expected_order = [
            "Guten Tag Maria Schmidt",
            "Edited letter source-of-truth sentinel opening",
            "Edited letter source-of-truth sentinel body",
        ]
        cursor = -1
        for label in expected_order:
            cursor = extracted.index(label, cursor + 1)
        self.assertIn("Bewerbung als Python Backend Engineer", extracted)
        self.assertNotIn("Bewerbung als Senior", extracted)
        self.assertIn("z. Hd. Maria Schmidt", extracted)
        self.assertNotIn("Sehr geehrte Damen und Herren", extracted)
        self.assertIn("Draft Route User", extracted)
        self.assertIn("Mit freundlichen", extracted)
        self.assertNotIn("Mein Backend-Fokus passt gut", extracted)

    def test_workbench_pdf_style_selector_shows_only_supported_styles(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )

        resp = self.client.get(f"/applications/drafts/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('option value="ats"', html)
        self.assertNotIn('option value="modern"', html)
        self.assertNotIn('option value="classic"', html)
        self.assertNotIn('option value="compact"', html)
        self.assertIn('id="pdfPreviewFrame"', html)
        self.assertIn('src="about:blank"', html)
        self.assertIn('id="pdfPreviewStatus"', html)
        self.assertIn('id="letterModeTabs"', html)
        self.assertIn('data-letter-mode="pdf_preview"', html)
        self.assertIn('data-pdf-status-ready=', html)
        self.assertIn('data-pdf-preview-title-letter=', html)
        self.assertIn('id="exportPdfLink"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertLess(html.find("dom_helpers.js"), html.find("applications_draft_workbench.js"))
        config_match = re.search(
            r'<script(?P<attrs>[^>]*id="draft-workbench-config"[^>]*)></script>',
            html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(config_match)
        config_attrs = config_match.group("attrs")
        for attr in sorted(
            dataset_key_to_attr(key)
            for key in js_call_args("app/web/static/applications_draft_workbench.js", "requireConfig")
        ):
            with self.subTest(attr=attr):
                self.assertIn(attr + "=", config_attrs)

    def test_workbench_js_uses_shared_dom_helpers_without_html_fallbacks(self):
        source = (ROOT / "app/web/static/applications_draft_workbench.js").read_text(encoding="utf-8")
        self.assertIn("Missing JobhuntDom helpers", source)
        self.assertNotIn(".innerHTML", source)
        self.assertNotIn("navigator.clipboard.writeText", source)

    def test_export_resume_pdf_ats_uses_current_saved_resume_text(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        edited_resume = (
            "PersГ¶nliche Daten\n"
            "- E-Mail: edited-export@example.com\n"
            "- Standort: Berlin\n\n"
            "PersГ¶nliches Profil\n"
            "Edited export summary unique.\n\n"
            "Relevante Projekte\n"
            "2024 | Export Project | Portfolio\n"
            "- Modern export uses edited resume text sentinel.\n"
        )
        save_resp = self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "resume", "text": edited_resume},
            headers=self._json_headers(),
        )
        self.assertEqual(save_resp.status_code, 200)

        resp = self.client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=ats")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "application/pdf")
        self.assertIn('filename="Lebenslauf_Draft_Route_User_ACME_', resp.headers.get("Content-Disposition") or "")

        extracted = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(resp.data)).pages)
        self.assertIn("edited-export@example.com", extracted)
        self.assertIn("Export Project", extracted)
        self.assertIn("edited resume text sentinel", extracted.lower())

    def test_export_resume_pdf_prefers_current_role_line_from_saved_text(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        edited_resume = (
            "Persönliche Daten\n"
            "- Zielposition: Hands-on Platform Engineer\n"
            "- E-Mail: draft-route@example.com\n"
            "- Standort: Berlin\n\n"
            "Persönliches Profil\n"
            "Current text should win for export subtitle.\n"
        )
        save_resp = self.client.post(
            f"/applications/drafts/{job_id}/save",
            data={"section": "resume", "text": edited_resume},
            headers=self._json_headers(),
        )
        self.assertEqual(save_resp.status_code, 200)

        resp = self.client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=ats")
        self.assertEqual(resp.status_code, 200)
        extracted = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(resp.data)).pages)
        self.assertIn("Hands-on Platform Engineer", extracted)
        self.assertNotIn("Senior Python Backend Engineer", extracted)

    def test_strip_resume_export_header_duplicates_removes_name_and_role_lines(self):
        text = (
            "Persönliche Daten\n"
            "- Zielposition: Python Engineer Unique\n"
            "- Draft Route User\n"
            "- E-Mail: draft-route@example.com\n"
            "- Standort: Berlin\n\n"
            "Persönliches Profil\n"
            "Backend-Fokus mit APIs."
        )
        cleaned = drafts_routes._strip_resume_export_header_duplicates(
            text,
            title="Draft Route User",
            subtitle="Python Engineer Unique",
        )
        self.assertNotIn("Zielposition: Python Engineer Unique", cleaned)
        self.assertNotIn("- Draft Route User", cleaned)
        self.assertIn("E-Mail: draft-route@example.com", cleaned)
        self.assertIn("Standort: Berlin", cleaned)

    def test_split_resume_export_sections_keeps_experience_entries_inside_same_block(self):
        text = (
            "Meine Erfahrungen\n"
            "08/2016 - 01/2023 | Role A | X\n"
            "- a1\n\n"
            "11/2021 - 10/2022 | Role B | Y\n"
            "- b1\n\n"
            "01/2016 - 01/2023 | Role C | Z\n"
            "- c1\n\n"
            "Sprachen\n"
            "Deutsch B1"
        )
        sections = drafts_routes._split_resume_export_sections(text)
        self.assertEqual(sections[0][0], "Meine Erfahrungen")
        self.assertIn("11/2021 - 10/2022 | Role B | Y", sections[0][1])
        self.assertIn("01/2016 - 01/2023 | Role C | Z", sections[0][1])
        self.assertEqual(sections[1][0], "Sprachen")

    def test_export_resume_pdf_ats_strips_name_and_role_duplicates_from_body(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = ApplicationDraft(
                job_id=job.id,
                user_id=self.active_user_id,
                resume_text=(
                    "Persönliche Daten\n"
                    "- Zielposition: Python Engineer Unique\n"
                    "- Draft Route User\n"
                    "- E-Mail: draft-route@example.com\n"
                    "- Standort: Berlin\n\n"
                    "Persönliches Profil\n"
                    "Backend-Fokus mit APIs."
                ),
                letter_text="",
            )
            db.add(draft)
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=ats")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "application/pdf")

        extracted = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(resp.data)).pages)
        self.assertEqual(extracted.count("Draft Route User"), 1)
        self.assertEqual(extracted.count("Python Engineer Unique"), 1)
        self.assertNotIn("Zielposition: Python Engineer Unique", extracted)
        self.assertIn("E-Mail:", extracted)
        self.assertIn("draft-route@example.com", extracted)
        self.assertIn("Standort:", extracted)
        self.assertIn("Berlin", extracted)

    def test_export_resume_pdf_ats_uses_compact_header_skills_and_static_languages(self):
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            assert profile is not None
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "personal-1",
                            "section": "personal",
                            "title": "Persönliche Daten",
                            "kind": "personal",
                            "items": [
                                {"key": "name", "label": "Name", "value": "Draft Route User"},
                                {"key": "address", "label": "Adresse", "value": "Builder Street 1"},
                                {"key": "phone", "label": "Telefon", "value": "+49 111"},
                                {"key": "email", "label": "E-Mail", "value": "builder@example.com"},
                                {"key": "location", "label": "Standort", "value": "Berlin"},
                                {"key": "driving_license", "label": "Fuehrerschein", "value": "B"},
                            ],
                        },
                        {
                            "id": "languages-1",
                            "section": "languages",
                            "title": "Sprachen",
                            "kind": "languages",
                            "items": [
                                {"id": "l1", "name": "Deutsch", "level": "B1, B2 in Vorbereitung"},
                                {"id": "l2", "name": "Englisch", "level": "technische Lesekenntnisse"},
                                {"id": "l3", "name": "Russisch", "level": "Muttersprache"},
                                {"id": "l4", "name": "Ukrainisch", "level": "Muttersprache"},
                            ],
                        },
                    ],
                },
                db=db,
            )
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = ApplicationDraft(
                job_id=job.id,
                user_id=self.active_user_id,
                resume_text=(
                    "Persönliche Daten\n"
                    "- Zielposition: Java Backend Entwickler\n"
                    "- Name: Draft Route User\n"
                    "- Adresse: Builder Street 1\n"
                    "- Telefon: +49 111\n"
                    "- E-Mail: builder@example.com\n"
                    "- Standort: Berlin\n"
                    "- Führerschein: B\n\n"
                    "Fähigkeiten\n"
                    "- Java\n"
                    "- Spring Boot\n"
                    "- AWS (Grundlagen)\n"
                    "- Maven / Gradle\n"
                    "- Maven / Gradle (Konfiguration und Nutzung)\n\n"
                    "Sprachen\n"
                    "- Deutsch B1\n\n"
                    "Persönliches Profil\n"
                    "Backend-Fokus mit APIs."
                ),
                letter_text="",
            )
            db.add(draft)
            db.commit()
            job_id = job.id
        finally:
            db.close()

        resp = self.client.get(f"/applications/drafts/{job_id}/export.pdf?section=resume&style=ats")
        self.assertEqual(resp.status_code, 200)

        extracted = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(resp.data)).pages)
        self.assertIn("Telefon:", extracted)
        self.assertIn("+49 111", extracted)
        self.assertIn("E-Mail:", extracted)
        self.assertIn("builder@example.com", extracted)
        self.assertIn("Standort:", extracted)
        self.assertIn("Berlin", extracted)
        self.assertNotIn("Adresse: Builder Street 1", extracted)
        self.assertNotIn("Führerschein: B", extracted)
        self.assertNotIn("Persönliche Daten", extracted)
        self.assertIn("Java | Spring Boot | AWS | Maven / Gradle", extracted)
        self.assertIn("Deutsch (B1, B2 in Vorbereitung)", extracted)
        self.assertIn("Englisch (technische Lesekenntnisse)", extracted)
        self.assertIn("Russisch, Ukrainisch (Muttersprache)", extracted)
        self.assertNotIn("Russisch (Muttersprache)", extracted)
        self.assertEqual(1, extracted.count("(Muttersprache)"))

    def test_document_section_filters_generated_and_existing_docs(self):
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            assert profile is not None
            db.add(
                CandidateDocument(
                    profile_id=profile.id,
                    doc_type="zeugnis",
                    original_name="zeugnis.pdf",
                    stored_name="zeugnis.pdf",
                    mime_type="application/pdf",
                    size_bytes=1234,
                )
            )
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
            db.commit()
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        resp = self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        draft_payload = resp.get_json()["draft"]
        action_html = str((draft_payload.get("fragments") or {}).get("action_center_html") or "")
        self.assertNotIn("Lebenslauf", action_html)
        self.assertNotIn("Anschreiben", action_html)
        self.assertNotIn("Zeugnisse", action_html)
        self.assertIn("Сертификаты", action_html)

    def test_workbench_hides_resume_until_llm_ready(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={})
        resp = self.client.get(f"/applications/drafts/{job_id}")
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode("utf-8")
        self.assertIn('data-section="resume"', html)
        self.assertIn('style="display:none;"', html)
        self.assertIn('data-section="llm"', html)

    def test_workbench_json_payload_excludes_server_only_llm_fields(self):
        db = self.Session()
        try:
            job = _insert_job(db, title="Python Engineer")
            add_job_to_pipeline(db, job.id, created_by="test")
            job_id = job.id
        finally:
            db.close()

        self.client.post(f"/applications/drafts/{job_id}/create", data={}, headers=self._json_headers())
        resp = self.client.post(
            f"/applications/drafts/{job_id}/llm-review",
            data={"response_text": _sample_llm_review_json()},
            headers=self._json_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        draft_payload = resp.get_json()["draft"]
        llm_review = draft_payload.get("llm_review") or {}
        self.assertNotIn("parsed", llm_review)
        self.assertNotIn("normalized", llm_review)
        self.assertNotIn("preview", llm_review)
        self.assertNotIn("profile_memory", draft_payload)
        self.assertNotIn("resume_baseline_text", draft_payload)
        self.assertNotIn("action_center", draft_payload)
        self.assertNotIn("action_state", draft_payload)
        self.assertNotIn("last_generated_at", draft_payload)
        self.assertNotIn("last_reviewed_at", draft_payload)


if __name__ == "__main__":
    unittest.main()
