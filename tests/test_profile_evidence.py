import unittest

from app.models import CandidateUnclearPhrase, User
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.profile_evidence import (
    LEARNING_RULE_VERSION,
    enqueue_unclear_phrases,
    load_learning_overrides,
    pending_unclear_phrases,
    resolve_unclear_phrase,
)
from tests.db_testkit import build_test_sessionmaker


class ProfileEvidenceUnclearPhrasesTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.db = self.Session()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _create_users(self) -> tuple[User, User]:
        first = User(name="First User", jobcenter_aktenzeichen="A", is_active=1)
        second = User(name="Second User", jobcenter_aktenzeichen="B", is_active=0)
        self.db.add_all([first, second])
        self.db.commit()
        self.db.refresh(first)
        self.db.refresh(second)
        return first, second

    def test_unclear_phrases_are_scoped_to_active_user(self):
        first, second = self._create_users()

        token = set_current_ingest_user_id(int(first.id))
        try:
            added_first = enqueue_unclear_phrases(
                self.db,
                phrases=["GraphQL-ish", "GraphQL-ish"],
                context_text="first context",
            )
            first_pending = pending_unclear_phrases(self.db)
        finally:
            reset_current_ingest_user_id(token)

        token = set_current_ingest_user_id(int(second.id))
        try:
            added_second = enqueue_unclear_phrases(
                self.db,
                phrases=["GraphQL-ish"],
                context_text="second context",
            )
            second_pending = pending_unclear_phrases(self.db)
        finally:
            reset_current_ingest_user_id(token)

        self.assertEqual(1, added_first)
        self.assertEqual(1, added_second)
        self.assertEqual([int(first.id)], [int(row.user_id) for row in first_pending])
        self.assertEqual([int(second.id)], [int(row.user_id) for row in second_pending])
        self.assertEqual(2, self.db.query(CandidateUnclearPhrase).count())

    def test_resolve_and_learning_overrides_ignore_other_users_and_legacy_rows(self):
        first, second = self._create_users()
        legacy = CandidateUnclearPhrase(
            user_id=None,
            phrase="legacy global",
            status="resolved",
            decision_type="must_trigger",
            seen_count=1,
        )
        second_row = CandidateUnclearPhrase(
            user_id=int(second.id),
            phrase="other user",
            status="resolved",
            decision_type="must_trigger",
            seen_count=1,
        )
        first_row = CandidateUnclearPhrase(
            user_id=int(first.id),
            phrase="graphql-ish",
            status="pending",
            rule_version=LEARNING_RULE_VERSION,
            seen_count=1,
        )
        self.db.add_all([legacy, second_row, first_row])
        self.db.commit()
        self.db.refresh(first_row)

        token = set_current_ingest_user_id(int(first.id))
        try:
            self.assertTrue(
                resolve_unclear_phrase(
                    self.db,
                    phrase_id=int(first_row.id),
                    decision_type="synonym",
                    decision_value="graphql",
                    decision_note="maps product wording",
                )
            )
            must_triggers, aliases = load_learning_overrides(self.db)
        finally:
            reset_current_ingest_user_id(token)

        self.assertEqual([], must_triggers)
        self.assertEqual("graphql", aliases.get("graphql-ish"))
        self.db.refresh(first_row)
        self.assertEqual(LEARNING_RULE_VERSION, int(first_row.rule_version))
        self.assertEqual("profile_ui", first_row.decision_source)
        self.assertEqual("maps product wording", first_row.decision_note)
        self.assertNotIn("legacy global", must_triggers)
        self.assertNotIn("other user", must_triggers)

        token = set_current_ingest_user_id(int(second.id))
        try:
            self.assertFalse(
                resolve_unclear_phrase(
                    self.db,
                    phrase_id=int(first_row.id),
                    decision_type="ignore",
                )
            )
            second_must_triggers, second_aliases = load_learning_overrides(self.db)
        finally:
            reset_current_ingest_user_id(token)

        self.assertEqual(["other user"], second_must_triggers)
        self.assertEqual({}, second_aliases)

    def test_learning_overrides_can_select_rule_version(self):
        first, _second = self._create_users()
        current_row = CandidateUnclearPhrase(
            user_id=int(first.id),
            phrase="current phrase",
            status="resolved",
            decision_type="must_trigger",
            rule_version=LEARNING_RULE_VERSION,
            seen_count=1,
        )
        stale_row = CandidateUnclearPhrase(
            user_id=int(first.id),
            phrase="stale phrase",
            status="resolved",
            decision_type="must_trigger",
            rule_version=LEARNING_RULE_VERSION - 1,
            seen_count=1,
        )
        self.db.add_all([current_row, stale_row])
        self.db.commit()

        token = set_current_ingest_user_id(int(first.id))
        try:
            current_must, _current_aliases = load_learning_overrides(self.db)
            stale_must, _stale_aliases = load_learning_overrides(
                self.db,
                rule_version=LEARNING_RULE_VERSION - 1,
            )
        finally:
            reset_current_ingest_user_id(token)

        self.assertEqual(["current phrase"], current_must)
        self.assertEqual(["stale phrase"], stale_must)


if __name__ == "__main__":
    unittest.main()
