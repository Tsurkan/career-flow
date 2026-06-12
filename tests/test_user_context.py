import unittest

from app.models import CandidateProfile, User
from app.services.ingest_runtime_context import (
    reset_current_ingest_user_id,
    set_current_ingest_user_id,
)
from app.services.user_context import (
    DEFAULT_PRIMARY_AKTENZEICHEN,
    DEFAULT_PRIMARY_NAME,
    ensure_default_users,
    get_active_user,
    get_or_create_profile_for_user,
    set_active_user,
)
from tests.db_testkit import build_test_sessionmaker


class UserContextTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_default_users_ignore_unscoped_candidate_profile(self):
        db = self.Session()
        try:
            db.add(
                CandidateProfile(
                    full_name="Legacy Profile",
                    jobcenter_aktenzeichen="legacy-az",
                )
            )
            db.commit()

            ensure_default_users(db)

            user = db.query(User).order_by(User.id.asc()).first()
            self.assertIsNotNone(user)
            self.assertEqual(DEFAULT_PRIMARY_NAME, user.name)
            self.assertEqual(DEFAULT_PRIMARY_AKTENZEICHEN, user.jobcenter_aktenzeichen)
        finally:
            db.close()

    def test_existing_user_profile_is_not_overwritten_by_unscoped_profile(self):
        db = self.Session()
        try:
            user = User(name="Active User", jobcenter_aktenzeichen="active-az", is_active=1)
            db.add(user)
            db.commit()
            db.refresh(user)
            active_profile = CandidateProfile(
                user_id=user.id,
                full_name="Active Profile",
                jobcenter_aktenzeichen="active-profile-az",
            )
            legacy_profile = CandidateProfile(
                full_name="Legacy Profile",
                jobcenter_aktenzeichen="legacy-az",
            )
            db.add_all([active_profile, legacy_profile])
            db.commit()

            profile = get_or_create_profile_for_user(db, user)

            self.assertEqual(active_profile.id, profile.id)
            self.assertEqual("Active Profile", profile.full_name)
            self.assertEqual("active-profile-az", profile.jobcenter_aktenzeichen)
            self.assertIsNotNone(db.query(CandidateProfile).filter_by(id=legacy_profile.id).first())
        finally:
            db.close()

    def test_unscoped_profile_is_not_adopted_at_runtime(self):
        db = self.Session()
        try:
            user = User(name="Active User", jobcenter_aktenzeichen="active-az", is_active=1)
            db.add(user)
            db.commit()
            db.refresh(user)
            legacy_profile = CandidateProfile(
                full_name="Legacy Profile",
                jobcenter_aktenzeichen="legacy-az",
            )
            db.add(legacy_profile)
            db.commit()

            profile = get_or_create_profile_for_user(db, user)

            self.assertNotEqual(legacy_profile.id, profile.id)
            self.assertEqual(user.id, profile.user_id)
            self.assertEqual("Active User", profile.full_name)
            self.assertEqual("active-az", profile.jobcenter_aktenzeichen)
            self.assertIsNone(
                db.query(CandidateProfile).filter_by(id=legacy_profile.id).first().user_id
            )
        finally:
            db.close()

    def test_active_user_prefers_ingest_runtime_user_without_request_session(self):
        db = self.Session()
        token = None
        try:
            first = User(name="First User", jobcenter_aktenzeichen="first-az", is_active=1)
            ingest = User(name="Ingest User", jobcenter_aktenzeichen="ingest-az", is_active=0)
            db.add_all([first, ingest])
            db.commit()
            token = set_current_ingest_user_id(int(ingest.id))

            resolved = get_active_user(db)

            self.assertIsNotNone(resolved)
            self.assertEqual(int(ingest.id), int(resolved.id))
        finally:
            if token is not None:
                reset_current_ingest_user_id(token)
            db.close()

    def test_active_user_uses_database_active_flag_without_request_session(self):
        db = self.Session()
        try:
            first = User(name="First User", jobcenter_aktenzeichen="first-az", is_active=0)
            active = User(name="DB Active User", jobcenter_aktenzeichen="active-az", is_active=1)
            db.add_all([first, active])
            db.commit()

            resolved = get_active_user(db)

            self.assertIsNotNone(resolved)
            self.assertEqual(int(active.id), int(resolved.id))
        finally:
            db.close()

    def test_set_active_user_persists_single_database_active_user(self):
        db = self.Session()
        try:
            first = User(name="First User", jobcenter_aktenzeichen="first-az", is_active=1)
            second = User(name="Second User", jobcenter_aktenzeichen="second-az", is_active=0)
            db.add_all([first, second])
            db.commit()
            db.refresh(first)
            db.refresh(second)

            changed = set_active_user(db, int(second.id))

            self.assertTrue(changed)
            self.assertEqual(0, int(db.get(User, int(first.id)).is_active or 0))
            self.assertEqual(1, int(db.get(User, int(second.id)).is_active or 0))
            resolved = get_active_user(db)
            self.assertIsNotNone(resolved)
            self.assertEqual(int(second.id), int(resolved.id))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
