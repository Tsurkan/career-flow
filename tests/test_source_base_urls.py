from app.config import settings
from app.services import ingest_arbeitnow, ingest_ba, ingest_jooble, ingest_kleinanzeigen


def test_source_base_urls_come_from_settings():
    assert ingest_ba.BA_BASE == settings.ba_api_base.rstrip("/")
    assert ingest_arbeitnow.ARBEITNOW_BASE == settings.arbeitnow_api_base.rstrip("/")
    assert ingest_kleinanzeigen.KLEINANZEIGEN_BASE == settings.kleinanzeigen_base_url.rstrip("/")
    assert ingest_jooble._jooble_base_url() == settings.jooble_api_base.rstrip("/")
