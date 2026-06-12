import io
import tempfile
import unittest
from pathlib import Path

from app.main import app
from app.models import CandidateDocument, CandidateProfile
from app.services.resume_builder import save_builder_payload
from app.services.user_context import SESSION_ACTIVE_USER_KEY
import app.web.routes.profile as profile_routes
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile


class ProfileRoutesTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.docs_dir = Path(self.tmp_dir.name) / "profile_docs"
        self.docs_dir.mkdir(parents=True, exist_ok=True)

        self.original_session_local = profile_routes.SessionLocal
        self.original_profile_docs_dir = profile_routes._profile_docs_dir

        profile_routes.SessionLocal = self.Session
        profile_routes._profile_docs_dir = lambda: self.docs_dir

    def tearDown(self):
        profile_routes.SessionLocal = self.original_session_local
        profile_routes._profile_docs_dir = self.original_profile_docs_dir
        self.engine.dispose()
        self.tmp_dir.cleanup()

    def _create_active_user_profile(self, db, **profile_fields):
        user, profile = create_test_user_profile(db, **profile_fields)
        with self.client.session_transaction() as session:
            session[SESSION_ACTIVE_USER_KEY] = int(user.id)
        return user, profile

    def test_profile_page_creates_profile_row_without_resume_import_ui(self):
        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)
        self.assertIn("Конструктор резюме", text)
        self.assertNotIn("/profile/import-resume", text)

        db = self.Session()
        try:
            self.assertEqual(db.query(CandidateProfile).count(), 1)
        finally:
            db.close()

    def test_profile_page_prefills_core_fields_from_resume_builder_payload(self):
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
                            ],
                        },
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": ["Backend engineer summary"],
                        },
                    ],
                },
                db=db,
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)
        self.assertIn('name="full_name"', text)
        self.assertIn('value="Max Mustermann"', text)
        self.assertIn('value="max@example.com"', text)

    def test_profile_page_syncs_builder_skills_into_profile(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db)
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "skills-1",
                            "section": "skills",
                            "title": "Fähigkeiten",
                            "kind": "list",
                            "items": ["Python", "FastAPI", "Docker"],
                        }
                    ],
                },
                db=db,
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            skills = (
                db.query(profile_routes.CandidateSkill)
                .filter(profile_routes.CandidateSkill.profile_id == profile.id)
                .order_by(profile_routes.CandidateSkill.skill_name.asc())
                .all()
            )
            self.assertEqual(["Docker", "FastAPI", "Python"], [row.skill_name for row in skills])
            self.assertTrue(all(row.level == "have" for row in skills))
        finally:
            db.close()

    def test_profile_page_shows_builder_connection_state(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Builder Snapshot")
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
                                "Name: Builder Snapshot",
                                "Target role: Backend Engineer",
                                "LinkedIn: https://linkedin.com/in/builder",
                            ],
                        },
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": ["Builder owned summary text"],
                        },
                        {
                            "id": "lang-1",
                            "section": "languages",
                            "title": "Sprachen",
                            "kind": "languages",
                            "items": [{"name": "Deutsch", "level": "B2"}],
                        },
                    ],
                },
                db=db,
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)
        self.assertIn("Связь с Resume Builder активна", text)
        self.assertIn("0 навыков", text)
        self.assertIn("0 проектов", text)
        self.assertIn("0 файлов", text)

    def test_profile_save_persists_core_fields(self):
        resp = self.client.post(
            "/profile/save",
            data={
                "full_name": "Saved User",
                "email": "saved@example.com",
                "phone": "+49 555",
                "city": "Berlin",
                "links_text": "https://github.com/saved-user\nhttps://linkedin.com/in/saved-user",
                "preferred_work_mode": "hybrid",
                "jobcenter_aktenzeichen": "DEMO-CASE-001",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertIsNotNone(profile)
            self.assertEqual("Saved User", profile.full_name)
            self.assertEqual("saved@example.com", profile.email)
            self.assertEqual("Berlin", profile.city)
            self.assertIn("github.com/saved-user", profile.links_text)
            self.assertIn("linkedin.com/in/saved-user", profile.links_text)
            self.assertEqual("hybrid", profile.preferred_work_mode)
            self.assertEqual("DEMO-CASE-001", profile.jobcenter_aktenzeichen)
        finally:
            db.close()

    def test_profile_skill_add_persists_structured_skill(self):
        resp = self.client.post(
            "/profile/skills/add",
            data={"skill_name": "Python", "skill_level": "have"},
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            profile = db.query(CandidateProfile).first()
            self.assertIsNotNone(profile)
            skills = (
                db.query(profile_routes.CandidateSkill)
                .filter(profile_routes.CandidateSkill.profile_id == profile.id)
                .all()
            )
            self.assertEqual(1, len(skills))
            self.assertEqual("Python", skills[0].skill_name)
        finally:
            db.close()

    def test_profile_skill_add_requires_skill_name(self):
        resp = self.client.post(
            "/profile/skills/add",
            data={"skill_name": " ", "skill_level": "have"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual("Укажите название навыка.", resp.get_data(as_text=True))

    def test_profile_skill_add_normalizes_name_and_merges_case_insensitive_duplicates(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Skill User")
            db.add(
                profile_routes.CandidateSkill(
                    profile_id=profile.id,
                    skill_name="Python",
                    level="learning",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.post(
            "/profile/skills/add",
            data={"skill_name": "python", "skill_level": "have"},
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            skills = (
                db.query(profile_routes.CandidateSkill)
                .order_by(profile_routes.CandidateSkill.skill_name.asc())
                .all()
            )
            self.assertEqual(1, len(skills))
            self.assertEqual("Python", skills[0].skill_name)
            self.assertEqual("have", skills[0].level)
        finally:
            db.close()

    def test_profile_skill_cycle_level_updates_existing_skill(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Skill User")
            skill = profile_routes.CandidateSkill(
                profile_id=profile.id,
                skill_name="Docker",
                level="learning",
            )
            db.add(skill)
            db.commit()
            db.refresh(skill)
            skill_id = skill.id
        finally:
            db.close()

        resp = self.client.post(f"/profile/skills/{skill_id}/cycle-level")
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            skill = db.query(profile_routes.CandidateSkill).filter_by(id=skill_id).first()
            self.assertIsNotNone(skill)
            self.assertEqual("have", skill.level)
        finally:
            db.close()

    def test_profile_project_update_edits_existing_project(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Project User")
            project = profile_routes.CandidateProject(
                profile_id=profile.id,
                title="Legacy Project",
                summary_text="Old summary",
                stack_text="Python",
                result_text="Old result",
                evidence_link="https://old.example.com",
            )
            db.add(project)
            db.commit()
            db.refresh(project)
            project_id = project.id
        finally:
            db.close()

        resp = self.client.post(
            f"/profile/projects/{project_id}/update",
            data={
                "title": "Updated Project",
                "summary_text": "New summary",
                "stack_text": "Python, FastAPI",
                "result_text": "Improved result",
                "evidence_link": "https://new.example.com",
            },
        )
        self.assertEqual(resp.status_code, 302)

        db = self.Session()
        try:
            project = db.query(profile_routes.CandidateProject).filter_by(id=project_id).first()
            self.assertIsNotNone(project)
            self.assertEqual("Updated Project", project.title)
            self.assertEqual("New summary", project.summary_text)
            self.assertEqual("Python, FastAPI", project.stack_text)
            self.assertEqual("Improved result", project.result_text)
            self.assertEqual("https://new.example.com", project.evidence_link)
        finally:
            db.close()

    def test_profile_project_evidence_link_uses_safe_href_only(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Project Link User")
            db.add(
                profile_routes.CandidateProject(
                    profile_id=profile.id,
                    title="Unsafe Link Project",
                    summary_text="Summary",
                    stack_text="Python",
                    result_text="Result",
                    evidence_link="javascript:alert(1)",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)

        self.assertNotIn('href="javascript:alert(1)"', text)
        self.assertIn('value="javascript:alert(1)"', text)

    def test_profile_project_title_is_clickable_when_evidence_link_is_safe(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Project Link User")
            db.add(
                profile_routes.CandidateProject(
                    profile_id=profile.id,
                    title="Telegram Bot",
                    summary_text="Summary",
                    stack_text="Python",
                    result_text="Result",
                    evidence_link="https://github.com/example/telegram-bot",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)

        self.assertIn('href="https://github.com/example/telegram-bot"', text)
        self.assertIn(">Telegram Bot</a>", text)
        self.assertIn("GitHub", text)
        self.assertIn("Показать детали", text)
        self.assertIn("Скрыть детали", text)

    def test_profile_links_block_uses_profile_links_text(self):
        db = self.Session()
        try:
            self._create_active_user_profile(
                db,
                full_name="Links User",
                links_text="https://github.com/example-user\nhttps://linkedin.com/in/example-user",
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)

        self.assertIn("Ссылки", text)
        self.assertIn('href="https://github.com/example-user"', text)
        self.assertIn('href="https://linkedin.com/in/example-user"', text)
        self.assertIn("GitHub", text)
        self.assertIn("LinkedIn", text)

    def test_profile_project_add_form_collapses_when_projects_exist(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Project Fold User")
            db.add(
                profile_routes.CandidateProject(
                    profile_id=profile.id,
                    title="Existing Project",
                    summary_text="Summary",
                    stack_text="Python",
                    result_text="Result",
                    evidence_link="https://example.com/project",
                )
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)

        self.assertIn('class="project-add-fold" ', text)
        self.assertNotIn('class="project-add-fold" open', text)

    def test_document_upload_download_and_delete_flow(self):
        upload_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "diploma",
                "file": (io.BytesIO(b"%PDF-1.4\nTest PDF"), "diploma.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(CandidateDocument).first()
            self.assertIsNotNone(row)
            doc_id = row.id
            saved_path = self.docs_dir / row.stored_name
            self.assertTrue(saved_path.exists())
            self.assertGreaterEqual(row.size_bytes, 1)
        finally:
            db.close()

        download_resp = self.client.get(f"/profile/documents/{doc_id}/download")
        self.assertEqual(download_resp.status_code, 200)
        self.assertIn("application/pdf", (download_resp.content_type or ""))
        self.assertTrue((download_resp.data or b"").startswith(b"%PDF-1.4"))

        open_resp = self.client.get(f"/profile/documents/{doc_id}/open")
        self.assertEqual(open_resp.status_code, 200)
        self.assertIn("application/pdf", (open_resp.content_type or ""))
        self.assertTrue((open_resp.data or b"").startswith(b"%PDF-1.4"))

        delete_resp = self.client.post(f"/profile/documents/{doc_id}/delete")
        self.assertEqual(delete_resp.status_code, 302)

        db = self.Session()
        try:
            row_after = db.query(CandidateDocument).filter(CandidateDocument.id == doc_id).first()
            self.assertIsNone(row_after)
        finally:
            db.close()

    def test_document_public_link_can_be_uploaded_and_updated(self):
        upload_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "certificate",
                "public_link": "https://cert.example.org/verify/abc",
                "file": (io.BytesIO(b"%PDF-1.4\nTest PDF"), "telc.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(CandidateDocument).first()
            self.assertIsNotNone(row)
            doc_id = int(row.id)
            self.assertEqual("https://cert.example.org/verify/abc", row.public_link)
        finally:
            db.close()

        page = self.client.get("/profile").get_data(as_text=True)
        self.assertIn('href="https://cert.example.org/verify/abc"', page)
        self.assertIn("Nachweis online", page)

        update_resp = self.client.post(
            f"/profile/documents/{doc_id}/update",
            data={
                "title": "TELC B1 Zertifikat",
                "doc_type": "zeugnis",
                "public_link": "https://cert.example.org/verify/updated",
            },
        )
        self.assertEqual(update_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(CandidateDocument).filter(CandidateDocument.id == doc_id).first()
            self.assertIsNotNone(row)
            self.assertEqual("TELC B1 Zertifikat.pdf", row.original_name)
            self.assertEqual("zeugnis", row.doc_type)
            self.assertEqual("https://cert.example.org/verify/updated", row.public_link)
        finally:
            db.close()

        page = self.client.get("/profile").get_data(as_text=True)
        self.assertIn("TELC B1 Zertifikat", page)
        self.assertIn("Ссылка", page)
        self.assertIn('href="https://cert.example.org/verify/updated"', page)
        self.assertIn(">TELC B1 Zertifikat</a>", page)
        self.assertNotIn("Публичный Nachweis-Link", page)

    def test_document_replace_updates_existing_record_and_removes_old_file(self):
        upload_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "certificate",
                "file": (io.BytesIO(b"%PDF-1.4\nOld PDF"), "old.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_resp.status_code, 302)

        db = self.Session()
        try:
            row = db.query(CandidateDocument).first()
            self.assertIsNotNone(row)
            doc_id = int(row.id)
            old_stored_name = row.stored_name
            old_path = self.docs_dir / old_stored_name
            self.assertTrue(old_path.exists())
        finally:
            db.close()

        replace_resp = self.client.post(
            f"/profile/documents/{doc_id}/replace",
            data={"file": (io.BytesIO(b"%PDF-1.4\nNew PDF"), "new.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(replace_resp.status_code, 302)

        db = self.Session()
        try:
            rows = db.query(CandidateDocument).all()
            self.assertEqual(1, len(rows))
            row = rows[0]
            self.assertEqual(doc_id, int(row.id))
            self.assertEqual("new.pdf", row.original_name)
            self.assertNotEqual(old_stored_name, row.stored_name)
            self.assertFalse((self.docs_dir / old_stored_name).exists())
            self.assertTrue((self.docs_dir / row.stored_name).exists())
        finally:
            db.close()

    def test_document_download_is_scoped_to_current_profile(self):
        db = self.Session()
        try:
            _, profile_1 = self._create_active_user_profile(db, full_name="Current")
            profile_2 = CandidateProfile(full_name="Other")
            db.add(profile_2)
            db.commit()
            db.refresh(profile_2)

            row = CandidateDocument(
                profile_id=profile_2.id,
                doc_type="cv",
                original_name="other.pdf",
                stored_name="other.pdf",
                mime_type="application/pdf",
                size_bytes=12,
            )
            db.add(row)
            db.commit()
            db.refresh(row)

            (self.docs_dir / row.stored_name).write_bytes(b"%PDF-1.4\nOther profile")
            doc_id = row.id
        finally:
            db.close()

        download_resp = self.client.get(f"/profile/documents/{doc_id}/download")
        self.assertEqual(download_resp.status_code, 404)

    def test_document_routes_reject_traversal_stored_name(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Traversal")
            outside_path = self.docs_dir.parent / "outside.pdf"
            outside_path.write_bytes(b"%PDF-1.4\nOutside secret")
            row = CandidateDocument(
                profile_id=profile.id,
                doc_type="diploma",
                original_name="outside.pdf",
                stored_name="../outside.pdf",
                mime_type="application/pdf",
                size_bytes=20,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            doc_id = int(row.id)
        finally:
            db.close()

        download_resp = self.client.get(f"/profile/documents/{doc_id}/download")
        self.assertEqual(download_resp.status_code, 404)
        self.assertNotIn(b"Outside secret", download_resp.data or b"")

        open_resp = self.client.get(f"/profile/documents/{doc_id}/open")
        self.assertEqual(open_resp.status_code, 404)
        self.assertNotIn(b"Outside secret", open_resp.data or b"")

        delete_resp = self.client.post(f"/profile/documents/{doc_id}/delete")
        self.assertEqual(delete_resp.status_code, 302)
        self.assertTrue(outside_path.exists())

        db = self.Session()
        try:
            self.assertIsNone(db.query(CandidateDocument).filter(CandidateDocument.id == doc_id).first())
        finally:
            db.close()

    def test_document_upload_validation(self):
        bad_type_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "unknown",
                "file": (io.BytesIO(b"%PDF-1.4\nX"), "resume.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_type_resp.status_code, 400)

        bad_ext_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "resume",
                "file": (io.BytesIO(b"plain text"), "resume.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_ext_resp.status_code, 400)

        bad_magic_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "diploma",
                "file": (io.BytesIO(b"not really a pdf"), "fake.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_magic_resp.status_code, 400)

        no_file_resp = self.client.post(
            "/profile/documents/upload",
            data={"doc_type": "resume"},
            content_type="multipart/form-data",
        )
        self.assertEqual(no_file_resp.status_code, 400)

    def test_profile_documents_reject_resume_and_cover_letter_types(self):
        resume_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "resume",
                "file": (io.BytesIO(b"%PDF-1.4\nAlias"), "resume.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resume_resp.status_code, 400)

        cv_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "cv",
                "file": (io.BytesIO(b"%PDF-1.4\nCV"), "cv.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(cv_resp.status_code, 400)

        cover_letter_resp = self.client.post(
            "/profile/documents/upload",
            data={
                "doc_type": "cover_letter",
                "file": (io.BytesIO(b"%PDF-1.4\nLetter"), "letter.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(cover_letter_resp.status_code, 400)

    def test_profile_page_hides_resume_builder_internal_documents(self):
        db = self.Session()
        try:
            _, profile = self._create_active_user_profile(db, full_name="Doc User")
            db.add_all(
                [
                    CandidateDocument(
                        profile_id=profile.id,
                        doc_type="cv",
                        original_name="resume.pdf",
                        stored_name="resume.pdf",
                        mime_type="application/pdf",
                        size_bytes=10,
                    ),
                    CandidateDocument(
                        profile_id=profile.id,
                        doc_type="cover_letter",
                        original_name="letter.pdf",
                        stored_name="letter.pdf",
                        mime_type="application/pdf",
                        size_bytes=10,
                    ),
                    CandidateDocument(
                        profile_id=profile.id,
                        doc_type="diploma",
                        original_name="diploma.pdf",
                        stored_name="diploma.pdf",
                        mime_type="application/pdf",
                        size_bytes=10,
                    ),
                ]
            )
            db.commit()
        finally:
            db.close()

        resp = self.client.get("/profile")
        self.assertEqual(resp.status_code, 200)
        text = resp.get_data(as_text=True)
        self.assertIn("diploma", text)
        self.assertNotIn("resume.pdf", text)
        self.assertNotIn("letter.pdf", text)


if __name__ == "__main__":
    unittest.main()
