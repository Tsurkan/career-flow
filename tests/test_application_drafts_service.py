import json
import unittest

import app.services.application_drafts_core as drafts_core
from app.models import ApplicationDraft, ApplicationPipeline, CandidateProfile, Job, User, UserJob
from app.services.application_drafts import (
    PREFLIGHT_LETTER_MAX_CHARS,
    PREFLIGHT_REPORT_KEYS,
    PREFLIGHT_REPORT_VERSION,
    PREFLIGHT_RESUME_MAX_CHARS,
    apply_llm_review_to_draft,
    build_review_warnings,
    create_initial_drafts,
    ensure_llm_review_applied,
    get_job_and_pipeline,
    get_draft_by_job,
    get_draft_text,
    llm_review_state,
    parse_action_state_json,
    parse_preflight_report_json,
    resolve_resume_diff,
    restore_previous_draft_text,
    save_action_decision,
    save_draft_text,
    save_llm_review_response,
)
from app.services.application_drafts_generation import generation_norm
from app.services.application_drafts_resume import draft_resume_export_bundle
from app.services.application_pipeline import add_job_to_pipeline
from app.services.draft_workbench import (
    collect_draft_action_decision_form,
    collect_draft_llm_review_form,
    collect_draft_text_form,
)
from app.services.llm_review_contract import normalize_llm_review_payload
from app.services.normalize import make_fingerprint
from app.services.profile_evidence import parse_profile_memory_json, remember_profile_action
from app.services.resume_builder import (
    load_resume_builder_text,
    promote_profile_memory_fact_to_resume_builder,
    save_builder_payload,
    split_skill_items,
)
from app.services.time_utils import utc_now_naive
from tests.db_testkit import build_test_sessionmaker


def _insert_job(db, *, title: str = "Backend Engineer", source: str = "ba", with_url: bool = True, assign: bool = True) -> Job:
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
        url="https://example.org/job/1" if with_url else None,
        description_text="Python backend API platform reliability Linux Docker",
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
        _assign_job(db, user_id=1, job_id=int(job.id))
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
                        {"key": "name", "label": "Name", "value": profile.full_name or "Max Mustermann"},
                        {"key": "email", "label": "E-Mail-Adresse", "value": profile.email or "max@example.com"},
                    ],
                },
                {
                    "id": "profile-1",
                    "section": "profile",
                    "title": "Persoenliches Profil",
                    "kind": "paragraph",
                    "items": ["Backend Engineer with APIs and automation focus."],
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
                            "bullets": ["Implemented APIs", "Worked with PostgreSQL and Docker"],
                        }
                    ],
                },
            ],
        },
        db=db,
    )


def _ensure_user(db, user_id: int) -> None:
    row = db.query(User).filter(User.id == int(user_id)).first()
    if row is not None:
        return
    row = User(
        id=int(user_id),
        name=f"User {int(user_id)}",
        jobcenter_aktenzeichen=f"AZ-{int(user_id)}",
        is_active=0,
    )
    db.add(row)
    db.commit()
    db.refresh(row)


def _assign_job(db, *, user_id: int, job_id: int) -> None:
    _ensure_user(db, user_id)
    db.add(UserJob(user_id=int(user_id), job_id=int(job_id), score=10.0, is_excluded=0))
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
                        "Zusammenarbeit mit Produkt und Technik bei neuen Features.",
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
            "opening": ["mit groГџem Interesse habe ich Ihre Ausschreibung gelesen."],
            "body_fit": ["Mein Backend-Fokus passt gut zu Ihrer Rolle."],
            "body_gap": ["Wo Themen darГјber hinausgehen, bleibe ich bewusst bei belegbaren Aussagen."],
            "closing": ["Gerne erlГ¤utere ich meine Motivation und Erfahrung persГ¶nlich."],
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
                        "label": "РќРµС‚",
                        "resume_snippets": [{"action": "nothing", "target_slot": "resume.skills", "text": ""}],
                        "letter_snippets": [{"action": "nothing", "target_slot": "letter.body_fit", "text": ""}],
                    },
                    {
                        "value": "basic",
                        "label": "Р‘Р°Р·РѕРІРѕ",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Linux-Grundkenntnisse"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Linux-Grundkenntnisse bringe ich ebenfalls mit."}],
                    },
                    {
                        "value": "work",
                        "label": "Р’ СЂР°Р±РѕС‚Рµ",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Linux"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Praktische Linux-Erfahrung aus dem Arbeitskontext bringe ich mit."}],
                    },
                ],
            }
        ],
        "documents_plan": [
            {"subject_key": "zeugnis", "short_label": "Zeugnisse", "required": True, "detail": ""},
            {"subject_key": "certificate", "short_label": "Zertifikate", "required": False, "detail": ""},
        ],
        "growth_plan": [
            {"type": "technology", "subject_key": "kubernetes", "short_label": "Kubernetes", "detail": "FГјr Г¤hnliche Rollen ausbauen."},
            {"type": "certificate", "subject_key": "aws_cert", "short_label": "AWS-Zertifikat", "detail": "Kann Cloud-Gaps glaubhaft schlieГџen."},
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


class ApplicationDraftsServiceTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        db = self.Session()
        try:
            profile = CandidateProfile(
                full_name="Service Test User",
                email="service@example.com",
            )
            db.add(profile)
            db.commit()
            db.refresh(profile)
            self.profile_id = profile.id
            _seed_resume_builder(db, profile)
        finally:
            db.close()

    def tearDown(self):
        self.engine.dispose()

    def test_draft_workbench_form_collectors_normalize_payloads(self):
        self.assertEqual(
            collect_draft_text_form({"text": "resume text"}),
            {"text": "resume text"},
        )
        self.assertEqual(
            collect_draft_llm_review_form({"response_text": "{\"ok\": true}"}),
            {"response_text": "{\"ok\": true}"},
        )
        payload = collect_draft_action_decision_form(
            {
                "action_key": "skill:python",
                "status": "builder",
                "kind": "skill",
                "text": "Python",
                "question_id": "q1",
                "subject_key": "resume",
                "save_to_profile": "on",
            }
        )
        self.assertEqual(payload["action_key"], "skill:python")
        self.assertEqual(payload["status"], "builder")
        self.assertTrue(payload["save_to_profile"])

    def test_review_warnings_use_i18n_messages(self):
        job = Job(
            source="user_added",
            title="Manual Vacancy",
            company_name="ACME",
            url="",
            description_text="",
        )
        draft = ApplicationDraft(job_id=1, resume_text="", letter_text="", llm_review_json="")

        warnings = build_review_warnings(job, None, draft, candidate_profile=None)
        by_code = {str(row.get("code") or ""): str(row.get("message") or "") for row in warnings}

        self.assertEqual(
            by_code.get("resume_empty"),
            "Раздел резюме пустой. Рекомендуется заполнить перед откликом.",
        )
        self.assertEqual(
            by_code.get("llm_review_missing"),
            "Сначала вставьте и сохраните JSON-ответ ChatGPT, затем система соберет черновик и проверки.",
        )

    def test_split_skill_items_supports_colon(self):
        rows = split_skill_items(["NoSQL: MongoDB, Firebase"])
        self.assertIn("NoSQL", rows)
        self.assertIn("MongoDB", rows)
        self.assertIn("Firebase", rows)

    def test_create_initial_drafts_starts_empty_without_llm(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            profile = drafts_core.get_candidate_profile(db)
            assert profile is not None
            _seed_resume_builder(db, profile)
            draft = create_initial_drafts(db, job.id)
            self.assertEqual("", draft.resume_text or "")
            self.assertEqual("", draft.letter_text or "")
        finally:
            db.close()

    def test_save_llm_review_response_only_persists_raw_and_json(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            self.assertTrue((draft.llm_review_json or "").strip())
            self.assertFalse((draft.resume_text or "").strip())
            self.assertFalse((draft.letter_text or "").strip())
        finally:
            db.close()

    def test_ensure_llm_review_applied_generates_resume_and_letter(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            draft = ensure_llm_review_applied(db, job.id)
            assert draft is not None
            self.assertIn("Senior Python Backend Engineer", draft.resume_text or "")
            self.assertIn("Sehr geehrte Damen und Herren,", draft.letter_text or "")
            self.assertIn("mit groГџem Interesse", draft.letter_text or "")
            self.assertIn("Mit freundlichen", draft.letter_text or "")
            self.assertTrue((draft.resume_diff_json or "").strip())
            self.assertTrue((draft.resume_export_model_json or "").strip())
            diff_payload = json.loads(draft.resume_diff_json or "{}")
            self.assertGreaterEqual(int(diff_payload.get("changed_sections") or 0), 1)
            report = parse_preflight_report_json(draft.preflight_report_json)
            self.assertTrue(report.get("llm_review_present"))
            self.assertGreaterEqual(int(report.get("ats_estimated_pages") or 0), 1)
            self.assertIn("ats_warnings", report)
        finally:
            db.close()

    def test_preflight_report_pins_stable_contract_and_signal_groups(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            job.description_text = "Bitte Anschreiben einreichen. Zertifikate sind von Vorteil."
            db.commit()
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            draft = ensure_llm_review_applied(db, job.id)
            assert draft is not None

            report = parse_preflight_report_json(draft.preflight_report_json)

            self.assertEqual(PREFLIGHT_REPORT_VERSION, report.get("contract_version"))
            self.assertEqual(set(PREFLIGHT_REPORT_KEYS), set(report.keys()))
            self.assertEqual(
                {
                    "resume_max_chars": PREFLIGHT_RESUME_MAX_CHARS,
                    "letter_max_chars": PREFLIGHT_LETTER_MAX_CHARS,
                },
                report.get("thresholds"),
            )
            self.assertEqual(
                {
                    "requires_cover_letter": True,
                    "required_documents": ["cover_letter", "cv"],
                    "recommended_documents": ["certificate"],
                },
                report.get("vacancy_signals"),
            )
            self.assertEqual(
                {
                    "required_documents": ["Zeugnisse"],
                    "optional_documents": ["Zertifikate"],
                },
                report.get("llm_hints"),
            )
        finally:
            db.close()

    def test_llm_review_state_returns_saved_normalized_payload(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            state = llm_review_state(draft, persist_payload=True, db=db)
            self.assertTrue(state["parse_ok"])
            self.assertIn("resume_output", state["normalized_payload"])
            self.assertEqual([], list(state["validation_errors"] or []))
        finally:
            db.close()

    def test_llm_review_state_reports_validation_errors_for_invalid_raw(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = save_llm_review_response(db, job.id, raw_text="not a json object")
            state = llm_review_state(draft, persist_payload=True, db=db)
            self.assertFalse(state["parse_ok"])
            self.assertEqual({}, state["normalized_payload"])
            self.assertEqual(
                ["Не найден JSON-объект. Вставьте полный JSON-ответ ChatGPT без markdown-обертки или лишнего текста."],
                list(state["validation_errors"] or []),
            )
        finally:
            db.close()

    def test_changed_llm_review_json_triggers_regeneration(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            first = ensure_llm_review_applied(db, job.id)
            assert first is not None
            first_text = str(first.resume_text or "")
            first_hash = str(first.last_applied_llm_review_hash or "")
            self.assertTrue(first_hash)

            updated = json.loads(_sample_llm_review_json())
            updated["resume_output"]["headline"] = "Python Platform Engineer"
            updated["resume_output"]["summary"] = [
                "Python Platform Engineer mit Fokus auf APIs, Plattformbetrieb und Automation."
            ]
            save_llm_review_response(db, job.id, raw_text=json.dumps(updated, ensure_ascii=False))

            refreshed = ensure_llm_review_applied(db, job.id)
            assert refreshed is not None
            self.assertIn("Python Platform Engineer", refreshed.resume_text or "")
            self.assertNotEqual(first_text, refreshed.resume_text or "")
            self.assertNotEqual(first_hash, str(refreshed.last_applied_llm_review_hash or ""))
        finally:
            db.close()

    def test_generation_norm_applies_profile_memory_answer(self):
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            assert profile is not None
            remember_profile_action(
                db,
                profile=profile,
                kind="term",
                text="Linux",
                status="work",
                question_id="linux_depth",
            )
            db.commit()
            parsed = json.loads(_sample_llm_review_json())
            norm = generation_norm(normalize_llm_review_payload(parsed), candidate_profile=profile, action_state={})
            self.assertEqual([], list(norm.get("question_items") or []))
            self.assertIn("Linux", list((norm.get("resume_output") or {}).get("skills") or []))
        finally:
            db.close()

    def test_generation_norm_keeps_resume_builder_language_wording(self):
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
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Profil",
                            "kind": "paragraph",
                            "items": ["Backend Engineer."],
                        },
                        {
                            "id": "languages-1",
                            "section": "languages",
                            "title": "Sprachen",
                            "kind": "languages",
                            "items": [
                                {"id": "lang-de", "name": "Deutsch", "level": "B2, Zertifikat vorhanden"},
                                {
                                    "id": "lang-en",
                                    "name": "Englisch",
                                    "level": "technische Dokumentation sicher lesbar, muendliche Kommunikation wird aufgefrischt",
                                },
                            ],
                        },
                    ],
                },
                db=db,
            )
            parsed = json.loads(_sample_llm_review_json())
            parsed["resume_output"]["languages"] = ["Deutsch B2", "Englisch - technische Lesekenntnisse"]

            norm = generation_norm(normalize_llm_review_payload(parsed), candidate_profile=profile, action_state={})

            self.assertEqual(
                [
                    "Deutsch (B2, Zertifikat vorhanden)",
                    "Englisch (technische Dokumentation sicher lesbar, muendliche Kommunikation wird aufgefrischt)",
                ],
                list((norm.get("resume_output") or {}).get("languages") or []),
            )
        finally:
            db.close()

    def test_generation_norm_keeps_resume_builder_education(self):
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
                            "id": "education-1",
                            "section": "education",
                            "title": "Bildung",
                            "kind": "timeline",
                            "items": [
                                {
                                    "id": "edu-master",
                                    "date": "Sep 2014 - Jun 2015",
                                    "title": "Magister Softwareentwicklung",
                                    "subtitle": "Staatliche Universitaet Cherson",
                                    "bullets": [
                                        "2026: Zeugnisbewertung für den ukrainischen Hochschulabschluss in Deutschland erhalten."
                                    ],
                                },
                                {
                                    "id": "edu-bachelor",
                                    "date": "Sep 2010 - Jun 2014",
                                    "title": "Bachelor IT, Softwareentwicklung",
                                    "subtitle": "Staatliche Universitaet Cherson",
                                    "bullets": [],
                                },
                            ],
                        },
                    ],
                },
                db=db,
            )
            parsed = json.loads(_sample_llm_review_json())
            parsed["resume_output"]["education"] = []

            norm = generation_norm(normalize_llm_review_payload(parsed), candidate_profile=profile, action_state={})
            education = list((norm.get("resume_output") or {}).get("education") or [])

            self.assertEqual(2, len(education))
            self.assertEqual("Magister Softwareentwicklung", education[0].get("title"))
            self.assertEqual("Bachelor IT, Softwareentwicklung", education[1].get("title"))
        finally:
            db.close()

    def test_generation_norm_keeps_resume_builder_personal_data_and_links(self):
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
                            "title": "Persoenliche Daten",
                            "kind": "personal",
                            "items": [
                                {"key": "name", "label": "Name", "value": "Builder User"},
                                {"key": "target_role", "label": "Zielposition", "value": "Builder Role"},
                                {"key": "phone", "label": "Telefon", "value": "+49 111"},
                                {"key": "email", "label": "E-Mail", "value": "builder@example.com"},
                                {"key": "location", "label": "Standort", "value": "Bensheim"},
                                {"key": "github", "label": "GitHub", "value": "https://github.com/builder-user"},
                            ],
                        },
                    ],
                },
                db=db,
            )
            parsed = json.loads(_sample_llm_review_json())
            parsed["resume_output"]["personal_data"] = [
                "Name: Wrong User",
                "E-Mail: [wrong@example.com](mailto:wrong@example.com)",
                "Standort: Wrong City",
            ]
            parsed["resume_output"]["links"] = ["https://github.com/wrong-user"]

            norm = generation_norm(normalize_llm_review_payload(parsed), candidate_profile=profile, action_state={})
            output = norm.get("resume_output") or {}

            self.assertEqual(
                [
                    "Name: Builder User",
                    "Telefon: +49 111",
                    "E-Mail: builder@example.com",
                    "Standort: Bensheim",
                ],
                list(output.get("personal_data") or []),
            )
            self.assertEqual(["https://github.com/builder-user"], list(output.get("links") or []))
        finally:
            db.close()

    def test_local_action_state_changes_generation_without_profile_write(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            save_action_decision(
                db,
                job.id,
                action_key="linux_depth",
                status="basic",
                kind="term",
                text="Linux",
                question_id="linux_depth",
                subject_key="linux",
            )
            draft = apply_llm_review_to_draft(db, job.id)
            self.assertIn("Linux-Grundkenntnisse", draft.resume_text or "")
            self.assertIn("Linux-Grundkenntnisse", draft.letter_text or "")
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            memory = parse_profile_memory_json(profile.profile_memory_json if profile else None)
            self.assertEqual({}, memory.get("answers") or {})
        finally:
            db.close()

    def test_explicit_promotion_adds_confirmed_term_to_resume_builder_baseline(self):
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            assert profile is not None

            result = promote_profile_memory_fact_to_resume_builder(
                db,
                profile=profile,
                kind="term",
                text="Linux",
            )
            db.commit()
            db.refresh(profile)

            self.assertTrue(result.get("ok"))
            self.assertTrue(result.get("changed"))
            self.assertIn("Linux", load_resume_builder_text(db, profile))
        finally:
            db.close()

    def test_profile_memory_action_does_not_mutate_resume_builder_baseline(self):
        db = self.Session()
        try:
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            assert profile is not None

            remember_profile_action(
                db,
                profile=profile,
                kind="term",
                text="Linux",
                status="work",
                question_id="linux_depth",
            )
            db.commit()
            db.refresh(profile)

            self.assertNotIn("Linux", load_resume_builder_text(db, profile))
        finally:
            db.close()

    def test_save_and_restore_manual_resume_text(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            ensure_llm_review_applied(db, job.id)
            first = save_draft_text(db, job.id, section="resume", text="First version.")
            self.assertIsNone(first.resume_diff_json)
            self.assertTrue((first.resume_export_model_json or "").strip())
            second = save_draft_text(db, job.id, section="resume", text="Second version.")
            self.assertEqual("First version.", (second.prev_resume_text or "").strip())
            self.assertTrue((second.resume_export_model_json or "").strip())
            restored = restore_previous_draft_text(db, job.id, section="resume")
            self.assertEqual("First version.", (restored.resume_text or "").strip())
            self.assertEqual("Second version.", (restored.prev_resume_text or "").strip())
            self.assertIsNone(restored.resume_diff_json)
            self.assertTrue((restored.resume_export_model_json or "").strip())
        finally:
            db.close()

    def test_resolve_resume_diff_backfills_for_unchanged_generated_resume(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            draft = ensure_llm_review_applied(db, job.id)
            assert draft is not None
            draft.resume_diff_json = None
            db.commit()
            db.refresh(draft)

            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()
            diff_payload = resolve_resume_diff(draft, db=db, candidate_profile=profile, persist=True)

            self.assertGreaterEqual(int(diff_payload.get("changed_sections") or 0), 1)
            self.assertTrue((draft.resume_diff_json or "").strip())
        finally:
            db.close()

    def test_resolve_resume_diff_skips_manual_resume_edits(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            save_llm_review_response(db, job.id, raw_text=_sample_llm_review_json())
            ensure_llm_review_applied(db, job.id)
            draft = save_draft_text(db, job.id, section="resume", text="Manual rewrite outside generator.")
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()

            diff_payload = resolve_resume_diff(draft, db=db, candidate_profile=profile, persist=True)

            self.assertEqual({}, diff_payload)
            self.assertIsNone(draft.resume_diff_json)
        finally:
            db.close()

    def test_draft_resume_export_bundle_rebuilds_invalid_cached_manual_model(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            manual_text = (
                "Zielposition: Softwareentwickler Java/Python\n\n"
                "Persönliche Daten\n"
                "- E-Mail: manual@example.com\n"
                "- Standort: Bensheim\n\n"
                "Profil\n"
                "Backend-orientierter Softwareentwickler mit Schwerpunkt Java und Python.\n\n"
                "Berufserfahrung\n"
                "2021 - 2024 | Backend Engineer | Example Systems\n"
                "- Entwicklung von REST-Services mit Java und PostgreSQL.\n\n"
                "Kenntnisse\n"
                "- Java\n"
                "- Python\n"
            )
            draft = save_draft_text(db, job.id, section="resume", text=manual_text)
            draft.resume_export_model_json = json.dumps(
                {
                    "role": "Softwareentwickler Java/Python",
                    "ats_contact_items": ["E-Mail: manual@example.com"],
                    "ordered_blocks": [
                        {
                            "section": "personal",
                            "title": "Persönliche Daten",
                            "kind": "personal",
                            "personal_items": [{"label": "E-Mail", "value": "manual@example.com"}],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            db.commit()
            db.refresh(draft)
            profile = db.query(CandidateProfile).filter(CandidateProfile.id == self.profile_id).first()

            bundle = draft_resume_export_bundle(draft, candidate_profile=profile)

            sections = [str(block.get("section") or "") for block in (bundle.get("model") or {}).get("ordered_blocks") or []]
            self.assertIn("profile", sections)
            self.assertIn("experience", sections)
            self.assertIn("skills", sections)
        finally:
            db.close()

    def test_save_action_decision_persists_question_metadata(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = save_action_decision(
                db,
                job.id,
                action_key="linux_depth",
                status="work",
                kind="term",
                text="Linux",
                question_id="linux_depth",
                subject_key="linux",
            )
            state = parse_action_state_json(draft.action_state_json)
            self.assertEqual("linux_depth", state["linux_depth"]["question_id"])
            self.assertEqual("linux", state["linux_depth"]["subject_key"])
        finally:
            db.close()

    def test_get_draft_text_strips_mailto_markdown_from_resume(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            draft = save_draft_text(
                db,
                job.id,
                section="resume",
                text="E-Mail: [user@example.com](mailto:user@example.com)",
            )
            self.assertEqual("E-Mail: user@example.com", get_draft_text(draft, "resume"))
        finally:
            db.close()

    def test_get_draft_by_job_ignores_unscoped_legacy_row(self):
        db = self.Session()
        original_active_user_id = drafts_core.get_active_user_id
        drafts_core.get_active_user_id = lambda _db: 77
        try:
            job = _insert_job(db, assign=False)
            _assign_job(db, user_id=77, job_id=int(job.id))
            db.add(ApplicationDraft(job_id=job.id, user_id=None, resume_text="legacy draft"))
            db.commit()

            draft = get_draft_by_job(db, job.id)
            self.assertIsNone(draft)

            created, was_created = drafts_core.get_or_create_draft(db, job.id)
            self.assertTrue(was_created)
            self.assertEqual(77, int(getattr(created, "user_id", 0) or 0))
            self.assertIsNone(created.resume_text)
            legacy = db.query(ApplicationDraft).filter_by(job_id=job.id, user_id=None).first()
            self.assertIsNotNone(legacy)
            self.assertEqual("legacy draft", str(getattr(legacy, "resume_text", "") or ""))
        finally:
            drafts_core.get_active_user_id = original_active_user_id
            db.close()

    def test_get_draft_by_job_returns_active_user_row(self):
        db = self.Session()
        original_active_user_id = drafts_core.get_active_user_id
        drafts_core.get_active_user_id = lambda _db: 77
        try:
            job = _insert_job(db, assign=False)
            _assign_job(db, user_id=77, job_id=int(job.id))
            db.add(ApplicationDraft(job_id=job.id, user_id=None, resume_text="legacy draft"))
            db.add(ApplicationDraft(job_id=job.id, user_id=77, resume_text="active draft"))
            db.commit()

            draft = get_draft_by_job(db, job.id)
            self.assertIsNotNone(draft)
            self.assertEqual(77, int(getattr(draft, "user_id", 0) or 0))
            self.assertEqual("active draft", str(getattr(draft, "resume_text", "") or ""))
        finally:
            drafts_core.get_active_user_id = original_active_user_id
            db.close()

    def test_get_job_and_pipeline_ignores_unscoped_legacy_pipeline(self):
        db = self.Session()
        original_active_user_id = drafts_core.get_active_user_id
        drafts_core.get_active_user_id = lambda _db: 77
        try:
            job = _insert_job(db, assign=False)
            _assign_job(db, user_id=77, job_id=int(job.id))
            db.add(ApplicationPipeline(job_id=job.id, user_id=None, status="new", created_by="legacy"))
            db.commit()

            _job, pipeline_item = get_job_and_pipeline(db, job.id)
            self.assertEqual(job.id, _job.id)
            self.assertIsNone(pipeline_item)
        finally:
            drafts_core.get_active_user_id = original_active_user_id
            db.close()

    def test_get_job_and_pipeline_returns_active_user_pipeline(self):
        db = self.Session()
        original_active_user_id = drafts_core.get_active_user_id
        drafts_core.get_active_user_id = lambda _db: 77
        try:
            job = _insert_job(db, assign=False)
            _assign_job(db, user_id=77, job_id=int(job.id))
            db.add(ApplicationPipeline(job_id=job.id, user_id=None, status="new", created_by="legacy"))
            db.add(ApplicationPipeline(job_id=job.id, user_id=77, status="reviewed", created_by="active"))
            db.commit()

            _job, pipeline_item = get_job_and_pipeline(db, job.id)
            self.assertIsNotNone(pipeline_item)
            self.assertEqual(77, int(getattr(pipeline_item, "user_id", 0) or 0))
            self.assertEqual("reviewed", str(getattr(pipeline_item, "status", "") or ""))
        finally:
            drafts_core.get_active_user_id = original_active_user_id
            db.close()

    def test_draft_helpers_reject_unassigned_job_id(self):
        db = self.Session()
        original_active_user_id = drafts_core.get_active_user_id
        drafts_core.get_active_user_id = lambda _db: 77
        try:
            job = _insert_job(db, assign=False)
            _ensure_user(db, 77)

            loaded_job, pipeline_item = get_job_and_pipeline(db, job.id)
            self.assertIsNone(loaded_job)
            self.assertIsNone(pipeline_item)
            self.assertIsNone(get_draft_by_job(db, job.id))
            with self.assertRaisesRegex(ValueError, "job not found"):
                drafts_core.get_or_create_draft(db, job.id)
            with self.assertRaisesRegex(ValueError, "job not found"):
                save_draft_text(db, job.id, section="resume", text="Should not write")
            self.assertIsNone(db.query(ApplicationDraft).filter_by(job_id=job.id).first())
        finally:
            drafts_core.get_active_user_id = original_active_user_id
            db.close()

    def test_preflight_marks_ats_overflow_for_very_long_resume(self):
        db = self.Session()
        try:
            job = _insert_job(db)
            add_job_to_pipeline(db, job.id, created_by="test")
            bulky_resume = (
                "Persoenliche Daten\n"
                "- Zielposition: Senior Python Backend Engineer\n"
                "- E-Mail: service@example.com\n"
                "- Standort: Berlin\n\n"
                "Persoenliches Profil\n"
                "Backend Engineer mit Fokus auf APIs, Reliability und Automatisierung.\n\n"
                "Fähigkeiten\n"
                + "\n".join([f"- Skill {idx}" for idx in range(1, 26)])
                + "\n\nMeine Erfahrungen\n"
                + "\n\n".join(
                    [
                        "\n".join(
                            [
                                f"202{idx % 10} | Role {idx} | Example GmbH",
                                *[
                                    f"- Responsibility {idx}-{bullet}: Built production systems, delivery workflows and integrations for backend services with explicit ATS-safe wording."
                                    for bullet in range(1, 5)
                                ],
                            ]
                        )
                        for idx in range(1, 10)
                    ]
                )
            )
            draft = save_draft_text(db, job.id, section="resume", text=bulky_resume)
            report = parse_preflight_report_json(draft.preflight_report_json)

            self.assertTrue(report.get("resume_too_long"))
            self.assertTrue(report.get("ats_overflow"))
            self.assertGreater(int(report.get("ats_estimated_pages") or 0), 2)
            self.assertTrue(list(report.get("ats_warnings") or []))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()

