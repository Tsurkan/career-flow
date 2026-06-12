from app.config import settings


def test_inactive_job_cleanup_default_is_30_days():
    assert settings.job_cleanup_inactive_days == 30
