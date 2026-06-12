import unittest
import uuid
import json
from pathlib import Path

from app.config import settings
from app.models import ApplicationDraft, ApplicationPipeline, CandidateDocument, CandidateProfile, Job, User, UserJob
from app.services.application_drafts import PREFLIGHT_LETTER_MAX_CHARS, PREFLIGHT_RESUME_MAX_CHARS
from app.services.application_submit_gate import (
    evaluate_pre_submit_gate,
    required_doc_types_for_job,
)
import app.services.application_submit_gate as submit_gate_service
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile


def _insert_job(db, *, title: str, description_text: str) -> Job:
    now = utc_now_naive()
    company = "Gate GmbH"
    city = "Berlin"
    fp = make_fingerprint(company, title)
    job = Job(
        source="ba",
        external_id=f"ext-{title.lower().replace(' ', '-')}",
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
        description_text=description_text,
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
    return job


def _assign_job(db, *, user_id: int, job_id: int) -> None:
    db.add(UserJob(user_id=int(user_id), job_id=int(job_id), score=0.0, is_excluded=0))
    db.commit()


def _preflight_report(
    *,
    contacts_ok: bool = True,
    resume_empty: bool = False,
    letter_empty: bool = False,
    resume_too_long: bool = False,
    letter_too_long: bool = False,
) -> str:
    return json.dumps(
        {
            "contacts_ok": contacts_ok,
            "has_links": True,
            "resume_empty": resume_empty,
            "letter_empty": letter_empty,
            "resume_too_long": resume_too_long,
            "letter_too_long": letter_too_long,
            "resume_chars": PREFLIGHT_RESUME_MAX_CHARS + 1 if resume_too_long else 120,
            "letter_chars": PREFLIGHT_LETTER_MAX_CHARS + 1 if letter_too_long else 120,
            "ats_blocks": [],
            "ats_warnings": [],
        },
        ensure_ascii=False,
    )


class ApplicationSubmitGateTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.docs_dir = settings.data_dir / "profile_docs"
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.created_files: list[Path] = []
        self.ingest_user_tokens: list[object] = []

    def tearDown(self):
        while self.ingest_user_tokens:
            reset_current_ingest_user_id(self.ingest_user_tokens.pop())
        for path in self.created_files:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self.engine.dispose()

    def _create_profile_with_cv(self, db, *, stored_exists: bool = True) -> CandidateProfile:
        _user, profile = create_test_user_profile(
            db,
            full_name="Max Mustermann",
            email="max@example.com",
        )

        stored_name = f"gate_cv_{uuid.uuid4().hex}.pdf"
        if stored_exists:
            path = self.docs_dir / stored_name
            path.write_bytes(b"%PDF-1.4\nTest CV")
            self.created_files.append(path)

        db.add(
            CandidateDocument(
                profile_id=profile.id,
                doc_type="cv",
                original_name="cv.pdf",
                stored_name=stored_name,
                mime_type="application/pdf",
                size_bytes=12,
            )
        )
        db.commit()
        self.ingest_user_tokens.append(set_current_ingest_user_id(int(profile.user_id)))
        return profile

    def test_required_doc_types_detect_required_vs_recommended(self):
        job = Job(
            title="Backend Engineer",
            description_text=(
                "Bitte Anschreiben und Arbeitszeugnis einreichen. "
                "Zertifikate sind von Vorteil."
            ),
        )
        minimum, required_extended, recommended = required_doc_types_for_job(job)
        self.assertIn("cv", minimum)
        self.assertIn("cover_letter", minimum)
        self.assertIn("zeugnis", required_extended)
        self.assertIn("certificate", recommended)

    def test_required_doc_types_without_required_cues_stays_recommended(self):
        job = Job(
            title="Backend Engineer",
            description_text="Zeugnisse und Zertifikate willkommen.",
        )
        minimum, required_extended, recommended = required_doc_types_for_job(job)
        self.assertEqual(minimum, ["cv"])
        self.assertEqual(required_extended, [])
        self.assertIn("zeugnis", recommended)
        self.assertIn("certificate", recommended)

    def test_gate_allows_apply_with_missing_recommended_docs(self):
        db = self.Session()
        try:
            job = _insert_job(
                db,
                title="Gate Missing Recommended",
                description_text="Zertifikate sind von Vorteil.",
            )
            profile = self._create_profile_with_cv(db)
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )
            self.assertTrue(gate.get("ok"))
            self.assertIn("certificate", gate.get("missing_recommended_docs") or [])
            self.assertEqual(gate.get("missing_required_docs"), [])
            self.assertTrue(any("cv: pdf_parse_failed:" in msg for msg in gate.get("warnings") or []))
        finally:
            db.close()

    def test_manual_apply_warnings_use_external_confirmation_wording(self):
        db = self.Session()
        try:
            job = _insert_job(
                db,
                title="Gate External Confirmation",
                description_text="Bitte Lebenslauf einreichen.",
            )
            profile = self._create_profile_with_cv(db)
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="reviewed",
                    created_by="test",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=profile.user_id,
                    resume_text="Lebenslauf vorhanden.",
                    letter_text="Anschreiben vorhanden.",
                    preflight_report_json=_preflight_report(),
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=True,
                override_reason="",
            )
            warnings = "\n".join(str(item) for item in (gate.get("warnings") or []))
            self.assertIn("External send confirmation recorded", warnings)
            self.assertNotIn("Manual apply", warnings)
        finally:
            db.close()

    def test_gate_blocks_when_required_document_is_unreadable(self):
        db = self.Session()
        try:
            job = _insert_job(
                db,
                title="Gate Missing Required File",
                description_text="Bitte Anschreiben einreichen.",
            )
            profile = self._create_profile_with_cv(db, stored_exists=False)
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )
            self.assertFalse(gate.get("ok"))
            self.assertTrue(any("Missing required documents" in msg for msg in gate.get("blocks") or []))
        finally:
            db.close()

    def test_gate_rejects_traversal_stored_document_path(self):
        db = self.Session()
        try:
            _user, profile = create_test_user_profile(
                db,
                full_name="Max Mustermann",
                email="max@example.com",
            )
            outside_path = self.docs_dir.parent / "outside.pdf"
            outside_path.write_bytes(b"%PDF-1.4\nOutside secret")
            self.created_files.append(outside_path)
            db.add(
                CandidateDocument(
                    profile_id=profile.id,
                    doc_type="cv",
                    original_name="outside.pdf",
                    stored_name="../outside.pdf",
                    mime_type="application/pdf",
                    size_bytes=20,
                )
            )
            job = _insert_job(
                db,
                title="Gate Traversal Document",
                description_text="Backend role without extra documents.",
            )
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.commit()
            self.ingest_user_tokens.append(set_current_ingest_user_id(int(profile.user_id)))

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )

            self.assertFalse(gate.get("ok"))
            self.assertIn("Required documents are unreadable: cv.", gate.get("blocks") or [])
            cv_quality = (gate.get("quality_report") or {}).get("cv") or []
            self.assertEqual(["file_missing"], cv_quality[0].get("errors"))
            self.assertEqual([], gate.get("document_manifest") or [])
        finally:
            db.close()

    def test_gate_accepts_generated_cover_letter_without_uploaded_document(self):
        db = self.Session()
        try:
            job = _insert_job(
                db,
                title="Gate Generated Cover Letter",
                description_text="Bitte Anschreiben einreichen.",
            )
            profile = self._create_profile_with_cv(db)
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=profile.user_id,
                    resume_text="Lebenslauf vorhanden",
                    letter_text="Anschreiben vorhanden",
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )
            self.assertTrue(gate.get("ok"))
            self.assertEqual(gate.get("missing_required_docs"), [])
            self.assertIn("cover_letter", gate.get("present_doc_types") or [])
            self.assertIn("Preflight report is missing.", gate.get("warnings") or [])
        finally:
            db.close()

    def test_gate_blocks_from_preflight_empty_resume_and_missing_contact(self):
        db = self.Session()
        try:
            profile = self._create_profile_with_cv(db)
            job = _insert_job(
                db,
                title="Gate Preflight Blocks",
                description_text="Backend role without extra documents.",
            )
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=profile.user_id,
                    resume_text="",
                    letter_text="Anschreiben vorhanden",
                    preflight_report_json=_preflight_report(
                        contacts_ok=False,
                        resume_empty=True,
                    ),
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )

            self.assertFalse(gate.get("ok"))
            self.assertIn("Resume draft is empty.", gate.get("blocks") or [])
            self.assertIn("Preflight: missing contact data.", gate.get("blocks") or [])
        finally:
            db.close()

    def test_gate_warns_from_preflight_length_thresholds(self):
        db = self.Session()
        try:
            profile = self._create_profile_with_cv(db)
            job = _insert_job(
                db,
                title="Gate Preflight Warnings",
                description_text="Backend role without extra documents.",
            )
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=profile.user_id,
                    resume_text="Lebenslauf vorhanden",
                    letter_text="Anschreiben vorhanden",
                    preflight_report_json=_preflight_report(
                        resume_too_long=True,
                        letter_too_long=True,
                    ),
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )

            self.assertTrue(gate.get("ok"))
            self.assertIn("Resume is too long.", gate.get("warnings") or [])
            self.assertIn("Cover letter is too long.", gate.get("warnings") or [])
        finally:
            db.close()

    def test_gate_warns_for_deterministic_de_language_quality(self):
        db = self.Session()
        try:
            profile = self._create_profile_with_cv(db)
            job = _insert_job(
                db,
                title="Gate Language Quality",
                description_text="Backend role without extra documents.",
            )
            _assign_job(db, user_id=profile.user_id, job_id=job.id)
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=profile.user_id,
                    status="apply_in_progress",
                    created_by="test",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=profile.user_id,
                    resume_text="Lebenslauf vorhanden.",
                    letter_text=(
                        "Mit großem Interesse bewerbe ich mich. "
                        "Mit großem Interesse möchte ich betonen, dass ich mit vielen verschiedenen "
                        "technischen und organisatorischen Aufgabenbereichen sowie meiner Motivation "
                        "für zuverlässige Softwareentwicklung einen Beitrag leisten kann."
                    ),
                    preflight_report_json=_preflight_report(),
                )
            )
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )

            self.assertTrue(gate.get("ok"))
            self.assertTrue(
                any("Cover letter: Repeated weak phrase:" in warning for warning in gate.get("warnings") or [])
            )
        finally:
            db.close()

    def test_gate_rejects_job_not_assigned_to_active_user_without_detail_leak(self):
        db = self.Session()
        try:
            owner = User(name="Gate Owner", jobcenter_aktenzeichen="2401", is_active=1)
            active = User(name="Gate Other", jobcenter_aktenzeichen="2402", is_active=0)
            db.add_all([owner, active])
            db.commit()
            db.refresh(owner)
            db.refresh(active)

            job = _insert_job(
                db,
                title="Gate Foreign Job",
                description_text="Bitte Anschreiben einreichen.",
            )
            _assign_job(db, user_id=int(owner.id), job_id=int(job.id))

            token = set_current_ingest_user_id(int(active.id))
            try:
                gate = evaluate_pre_submit_gate(
                    db,
                    job_id=job.id,
                    is_manual_apply=False,
                    override_reason="",
                )
            finally:
                reset_current_ingest_user_id(token)

            self.assertFalse(gate.get("ok"))
            self.assertEqual(["Job not found."], gate.get("blocks"))
            self.assertEqual([], gate.get("required_docs"))
            self.assertEqual([], gate.get("missing_required_docs"))
        finally:
            db.close()

    def test_gate_ignores_unscoped_pipeline_and_draft(self):
        db = self.Session()
        original_active_user_id = submit_gate_service.get_active_user_id
        try:
            active_user = User(name="Gate Active User", jobcenter_aktenzeichen="2400", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            submit_gate_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(
                db,
                title="Gate Active Preference",
                description_text="Bitte Anschreiben einreichen.",
            )

            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=None,
                    status="apply_in_progress",
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=None,
                    resume_text="Legacy resume text",
                    letter_text="Legacy cover letter text",
                )
            )
            profile = CandidateProfile(
                user_id=int(active_user.id),
                full_name="Gate User",
                email="gate-user@example.com",
            )
            db.add(profile)
            db.flush()
            _assign_job(db, user_id=int(active_user.id), job_id=job.id)
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )
            self.assertFalse(gate.get("ok"))
            self.assertIn("cover_letter", gate.get("missing_required_docs") or [])
            self.assertTrue(
                any("Draft not found." in str(warning or "") for warning in gate.get("warnings") or [])
            )
        finally:
            submit_gate_service.get_active_user_id = original_active_user_id
            db.close()

    def test_gate_uses_active_user_pipeline_and_draft(self):
        db = self.Session()
        original_active_user_id = submit_gate_service.get_active_user_id
        try:
            active_user = User(name="Gate Active User", jobcenter_aktenzeichen="2400", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            submit_gate_service.get_active_user_id = lambda _db: int(active_user.id)

            job = _insert_job(
                db,
                title="Gate Active Preference",
                description_text="Bitte Anschreiben einreichen.",
            )

            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=None,
                    status="apply_in_progress",
                    created_by="legacy",
                )
            )
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    status="new",
                    created_by="active",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=None,
                    resume_text="Legacy resume text",
                    letter_text="Legacy cover letter text",
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=int(active_user.id),
                    resume_text="",
                    letter_text="",
                )
            )
            profile = CandidateProfile(
                user_id=int(active_user.id),
                full_name="Gate User",
                email="gate-user@example.com",
            )
            db.add(profile)
            db.flush()
            _assign_job(db, user_id=int(active_user.id), job_id=job.id)
            db.commit()

            gate = evaluate_pre_submit_gate(
                db,
                job_id=job.id,
                is_manual_apply=False,
                override_reason="",
            )
            self.assertFalse(gate.get("ok"))
            self.assertIn("cover_letter", gate.get("missing_required_docs") or [])
            self.assertTrue(
                any(
                    "apply_in_progress" in str(block or "")
                    for block in (gate.get("blocks") or [])
                )
            )
        finally:
            submit_gate_service.get_active_user_id = original_active_user_id
            db.close()


if __name__ == "__main__":
    unittest.main()
