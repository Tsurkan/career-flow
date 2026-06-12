import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.main import app
from app.models import CandidateDocument, CandidateProfile, CandidateSkill
from app.services.resume_builder import save_builder_payload
from app.services.user_context import SESSION_ACTIVE_USER_KEY
import app.web.routes.resume_builder as resume_builder_routes
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile
from tests.frontend_contract_helpers import ROOT, dataset_key_to_attr, js_call_args


class ResumeBuilderRoutesTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self.original_session_local = resume_builder_routes.SessionLocal
        self.original_template_pdf_renderer = resume_builder_routes._render_builder_pdf_from_template
        self.original_profile_docs_dir = resume_builder_routes._profile_docs_dir
        resume_builder_routes.SessionLocal = self.Session
        self.tmpdir = tempfile.TemporaryDirectory()
        self.docs_root = Path(self.tmpdir.name) / "profile_docs"
        self.docs_root.mkdir(parents=True, exist_ok=True)
        resume_builder_routes._profile_docs_dir = lambda: self.docs_root
        resume_builder_routes._render_builder_pdf_from_template = lambda **_kwargs: b"%PDF-1.4\n%%EOF\n"

    def tearDown(self):
        resume_builder_routes.SessionLocal = self.original_session_local
        resume_builder_routes._render_builder_pdf_from_template = self.original_template_pdf_renderer
        resume_builder_routes._profile_docs_dir = self.original_profile_docs_dir
        for item in self.docs_root.glob("*.pdf"):
            try:
                item.unlink()
            except OSError:
                pass
        try:
            self.docs_root.rmdir()
        except OSError:
            pass
        self.tmpdir.cleanup()
        self.engine.dispose()

    def _create_active_user_profile(self, db, **profile_fields):
        user, profile = create_test_user_profile(db, **profile_fields)
        with self.client.session_transaction() as session:
            session[SESSION_ACTIVE_USER_KEY] = int(user.id)
        return user, profile

    def test_resume_builder_page_import_review_apply_and_save(self):
        db = self.Session()
        try:
            self._create_active_user_profile(db, full_name="Builder", email="builder@example.com")
        finally:
            db.close()

        page = self.client.get("/resume-builder")
        self.assertEqual(page.status_code, 200)
        page_text = page.get_data(as_text=True)
        self.assertIn("/resume-builder/import-pdf", page_text)
        self.assertLess(page_text.find("dom_helpers.js"), page_text.find("resume_builder.js"))
        config_match = re.search(
            r'<script(?P<attrs>[^>]*id="resume-builder-config"[^>]*)></script>',
            page_text,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(config_match)
        config_attrs = config_match.group("attrs")
        for attr in sorted(
            dataset_key_to_attr(key)
            for key in js_call_args("app/web/static/resume_builder.js", "requireConfig")
        ):
            with self.subTest(attr=attr):
                self.assertIn(attr + "=", config_attrs)
        messages_match = re.search(
            r'<script type="application/json" id="resume-builder-messages">\s*(?P<json>\{.*?\})\s*</script>',
            page_text,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(messages_match)
        messages = json.loads(messages_match.group("json"))
        required_messages = (
            js_call_args("app/web/static/resume_builder.js", "msg")
            | js_call_args("app/web/static/resume_builder.js", "formatMsg")
        )
        for key in sorted(required_messages):
            with self.subTest(message_key=key):
                self.assertIn(key, messages)
        self.assertIn("Временный предпросмотр, еще не сохранен", page_text)
        self.assertNotIn("Есть предыдущая версия", page_text)
        builder_js = (ROOT / "app/web/static/resume_builder.js").read_text(encoding="utf-8")
        self.assertIn("Missing JobhuntDom helpers", builder_js)
        self.assertNotIn(".innerHTML", builder_js)
        self.assertNotIn("window.open", builder_js)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertFalse((profile.resume_builder_payload_json or "").strip())
        finally:
            db.close()

        pdf_buf = io.BytesIO()
        pdf = canvas.Canvas(pdf_buf, pagesize=A4)
        pdf.drawString(72, 800, "Max Mustermann")
        pdf.drawString(72, 780, "max@example.com")
        pdf.drawString(72, 760, "+49 111 222 333")
        pdf.drawString(72, 740, "https://github.com/max")
        pdf.drawString(72, 720, "PERSOENLICHE DATEN")
        pdf.drawString(72, 700, "Adresse")
        pdf.drawString(72, 680, "Bergstrasse 5")
        pdf.drawString(72, 660, "Bensheim, 64625 Germany")
        pdf.drawString(72, 640, "FAEHIGKEITEN")
        pdf.drawString(72, 620, "Python, FastAPI, PostgreSQL, Docker")
        pdf.drawString(72, 600, "Ich bin Backend-Entwickler mit Python und FastAPI.")
        pdf.save()

        import_resp = self.client.post(
            "/resume-builder/import-pdf",
            data={"file": (io.BytesIO(pdf_buf.getvalue()), "resume_import.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(import_resp.status_code, 302)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertEqual(profile.full_name, "Builder")
            self.assertEqual(profile.email, "builder@example.com")
            self.assertTrue((profile.resume_builder_pending_import_json or "").strip())

            docs = db.query(CandidateDocument).filter(CandidateDocument.doc_type == "cv").all()
            self.assertEqual(len(docs), 0)
            skills = db.query(CandidateSkill).all()
            self.assertEqual(len(skills), 0)
        finally:
            db.close()

        review_page = self.client.get("/resume-builder")
        self.assertEqual(review_page.status_code, 200)
        review_text = review_page.get_data(as_text=True)
        self.assertIn("Проверка импортированного PDF", review_text)
        self.assertIn("Оставить текущее", review_text)

        apply_resp = self.client.post(
            "/resume-builder/import-review",
            data={
                "action": "apply",
                "decision_full_name": "import",
                "decision_email": "import",
                "decision_phone": "import",
                "decision_city": "import",
                "decision_skills_text": "import",
            },
        )
        self.assertEqual(apply_resp.status_code, 302)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertEqual(profile.full_name, "Max Mustermann")
            self.assertEqual(profile.email, "max@example.com")
            self.assertEqual(profile.phone, "+49 111 222 333")
            self.assertEqual(profile.city, "Bensheim")
            self.assertFalse(hasattr(profile, "skills_text"))
            self.assertTrue((profile.resume_builder_payload_json or "").strip())
            self.assertTrue(int(profile.resume_builder_source_doc_id or 0) > 0)
            self.assertFalse((profile.resume_builder_pending_import_json or "").strip())

            docs = db.query(CandidateDocument).filter(CandidateDocument.doc_type == "cv").all()
            self.assertEqual(len(docs), 1)
            skills = db.query(CandidateSkill).order_by(CandidateSkill.skill_name.asc()).all()
            self.assertEqual(["Docker", "FastAPI", "PostgreSQL", "Python"], [row.skill_name for row in skills])
        finally:
            db.close()

        fragment = self.client.get("/resume-builder/preview-fragment")
        self.assertEqual(fragment.status_code, 200)
        self.assertIn("rd-page", (fragment.get_data(as_text=True) or ""))

        saved_page = self.client.get("/resume-builder")
        self.assertEqual(saved_page.status_code, 200)
        saved_page_text = saved_page.get_data(as_text=True)
        self.assertIn("Сохранено в БД", saved_page_text)

        resp = self.client.post(
            "/resume-builder/save",
            json={
                "revision": 1,
                "version": 1,
                "blocks": [
                    {
                        "id": "x1",
                        "section": "profile",
                        "title": "Persoenliches Profil",
                        "kind": "paragraph",
                        "items": ["Manual builder text"],
                    },
                    {
                        "id": "x2",
                        "section": "skills",
                        "title": "Fähigkeiten",
                        "kind": "list",
                        "items": ["Python", "FastAPI"],
                    },
                ],
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("ok"), True)
        self.assertIn("Manual builder text", payload.get("preview_text") or "")

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertIn("Manual builder text", profile.resume_builder_payload_json or "")
            backup_payload = json.loads(profile.resume_builder_payload_backup_json or "{}")
            backup_blocks = backup_payload.get("blocks") or []
            self.assertTrue(backup_blocks)
            skills = db.query(CandidateSkill).order_by(CandidateSkill.skill_name.asc()).all()
            skill_names = [row.skill_name for row in skills]
            skill_names_folded = {name.casefold() for name in skill_names}
            self.assertIn("python", skill_names_folded)
            self.assertIn("fastapi", skill_names_folded)
            self.assertEqual(len(skill_names_folded), len(skill_names))
        finally:
            db.close()

        page_with_backup = self.client.get("/resume-builder")
        self.assertEqual(page_with_backup.status_code, 200)
        page_with_backup_text = page_with_backup.get_data(as_text=True)
        self.assertIn("Есть предыдущая версия", page_with_backup_text)
        self.assertIn("Откатить к предыдущей версии", page_with_backup_text)

        restore_resp = self.client.post("/resume-builder/restore-backup")
        self.assertEqual(restore_resp.status_code, 302)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertNotIn("Manual builder text", profile.resume_builder_payload_json or "")
            self.assertIn("Manual builder text", profile.resume_builder_payload_backup_json or "")
        finally:
            db.close()

        pdf_preview = self.client.get("/resume-builder/preview.pdf")
        self.assertEqual(pdf_preview.status_code, 200)
        self.assertEqual(pdf_preview.mimetype, "application/pdf")

        pdf_export = self.client.get("/resume-builder/export.pdf")
        self.assertEqual(pdf_export.status_code, 200)
        self.assertEqual(pdf_export.mimetype, "application/pdf")

        reset_route = self.client.post("/resume-builder/reset-from-cv")
        self.assertEqual(reset_route.status_code, 404)

    def test_import_pdf_rejects_pdf_extension_with_non_pdf_content(self):
        db = self.Session()
        try:
            self._create_active_user_profile(db, full_name="Builder")
        finally:
            db.close()

        resp = self.client.post(
            "/resume-builder/import-pdf",
            data={"file": (io.BytesIO(b"not a pdf"), "fake.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 400)

    def test_resume_builder_save_rejects_stale_revision(self):
        db = self.Session()
        try:
            self._create_active_user_profile(db, full_name="Revision Test", email="rev@example.com")
        finally:
            db.close()

        first_save = self.client.post(
            "/resume-builder/save",
            json={
                "revision": 0,
                "version": 1,
                "blocks": [
                    {
                        "id": "p1",
                        "section": "profile",
                        "title": "Persoenliches Profil",
                        "kind": "paragraph",
                        "items": ["First revision text"],
                    }
                ],
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(first_save.status_code, 200)
        first_payload = first_save.get_json(silent=True) or {}
        self.assertEqual((first_payload.get("builder") or {}).get("revision"), 1)

        stale_save = self.client.post(
            "/resume-builder/save",
            json={
                "revision": 0,
                "version": 1,
                "blocks": [
                    {
                        "id": "p1",
                        "section": "profile",
                        "title": "Persoenliches Profil",
                        "kind": "paragraph",
                        "items": ["Stale overwrite text"],
                    }
                ],
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(stale_save.status_code, 409)
        stale_payload = stale_save.get_json(silent=True) or {}
        self.assertEqual(stale_payload.get("error"), "revision_conflict")
        self.assertEqual(stale_payload.get("current_revision"), 1)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertEqual(int(profile.resume_builder_revision or 0), 1)
            self.assertIn("First revision text", profile.resume_builder_payload_json or "")
            self.assertNotIn("Stale overwrite text", profile.resume_builder_payload_json or "")
        finally:
            db.close()

    def test_resume_builder_page_syncs_existing_builder_facts_into_profile(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db)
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
                                "Name: Max Mustermann",
                                "Email: max@example.com",
                                "Phone: +49 123",
                            ],
                        }
                    ],
                },
                db=db,
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/resume-builder")
        self.assertEqual(resp.status_code, 200)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertEqual("Max Mustermann", profile.full_name)
            self.assertEqual("max@example.com", profile.email)
            self.assertEqual("+49 123", profile.phone)
        finally:
            db.close()

    def test_resume_builder_page_shows_ownership_split(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(
                db,
                full_name="Linked User",
                email="linked@example.com",
                phone="+49 555",
                city="Berlin",
            )
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": ["Builder summary"],
                        }
                    ],
                },
                db=db,
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/resume-builder")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)
        self.assertIn("ownership-strip", text)
        self.assertGreaterEqual(text.count("ownership-card"), 2)
        self.assertIn("linked@example.com", text)

    def test_resume_builder_page_injects_profile_facts_into_builder_payload(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(
                db,
                full_name="Linked User",
                email="linked@example.com",
                phone="+49 555",
                city="Berlin",
            )
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": [],
                        }
                    ],
                },
                db=db,
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/resume-builder")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)
        self.assertIn("Linked User", text)
        self.assertIn("linked@example.com", text)
        self.assertIn("+49 555", text)


if __name__ == "__main__":
    unittest.main()
