import unittest

from app.services.test_db_guard import is_safe_test_postgres_url


class TestDbGuardTest(unittest.TestCase):
    def test_accepts_local_test_db_urls(self):
        self.assertTrue(
            is_safe_test_postgres_url(
                "postgresql+psycopg://careerflow:pw@127.0.0.1:5433/careerflow_test"
            )
        )
        self.assertTrue(
            is_safe_test_postgres_url(
                "postgresql://careerflow:pw@postgres:5432/test_careerflow"
            )
        )
        self.assertTrue(
            is_safe_test_postgres_url(
                "postgresql://careerflow:pw@careerflow-postgres:5432/careerflow_test"
            )
        )

    def test_rejects_non_test_db_name(self):
        self.assertFalse(
            is_safe_test_postgres_url(
                "postgresql+psycopg://careerflow:pw@127.0.0.1:5433/careerflow"
            )
        )

    def test_rejects_non_local_host(self):
        self.assertFalse(
            is_safe_test_postgres_url(
                "postgresql+psycopg://careerflow:pw@prod-db.internal:5432/careerflow_test"
            )
        )


if __name__ == "__main__":
    unittest.main()
