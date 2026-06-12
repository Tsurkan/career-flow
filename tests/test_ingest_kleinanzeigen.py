import json
import tempfile
import unittest
from datetime import datetime

import app.services.ingest_kleinanzeigen as mod


class _DummyDB:
    def refresh(self, _row):
        return None

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None


class IngestKleinanzeigenTest(unittest.TestCase):
    def test_norm_umlaut_slug_and_lookup(self):
        self.assertEqual(mod._norm_umlaut("straße äöü ÄÖÜ"), "strasse aeoeue aeoeue")
        self.assertEqual(mod._slugify_segment("München Süd"), "muenchen-sued")
        self.assertEqual(mod._lookup_key("Köln Innenstadt"), "koelninnenstadt")

    def test_load_city_code_index_compact(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tmp:
            json.dump({"München": 6411, "Koeln": "945"}, tmp, ensure_ascii=False)
            tmp_path = tmp.name

        idx = mod.load_city_code_index(tmp_path)
        self.assertEqual(idx[mod._lookup_key("München")], ("muenchen", 6411))
        self.assertEqual(idx[mod._lookup_key("Köln")], ("koeln", 945))

    def test_build_search_url_contract(self):
        self.assertEqual(
            mod.build_search_url(
                keyword=None,
                city_slug="frankfurt-am-main",
                city_code=1178,
                radius_km=50,
                page=1,
            ),
            f"{mod.KLEINANZEIGEN_BASE}/s-jobs/frankfurt-am-main/c102l1178r50",
        )
        self.assertEqual(
            mod.build_search_url(
                keyword="python backend",
                city_slug="frankfurt-am-main",
                city_code=1178,
                radius_km=50,
                page=2,
            ),
            f"{mod.KLEINANZEIGEN_BASE}/s-jobs/seite:2/frankfurt-am-main/python-backend/k0c102l1178r50",
        )
        self.assertEqual(
            mod.build_search_url(
                keyword=None,
                city_slug=None,
                city_code=None,
                radius_km=None,
                page=1,
            ),
            f"{mod.KLEINANZEIGEN_BASE}/s-jobs/c102",
        )
        self.assertEqual(
            mod.build_search_url(
                keyword="python backend",
                city_slug=None,
                city_code=None,
                radius_km=None,
                page=1,
            ),
            f"{mod.KLEINANZEIGEN_BASE}/s-jobs/python-backend/k0c102",
        )

    def test_normalize_radius(self):
        self.assertIsNone(mod.normalize_radius(0))
        self.assertEqual(mod.normalize_radius(23), 20)
        self.assertEqual(mod.normalize_radius(199), 200)

    def test_extract_articles_and_pagination(self):
        html = """
        <article class="foo aditem bar" data-adid="11"><div>x</div></article>
        <article data-adid='22'><div>y</div></article>
        <a rel="next" href="/s-jobs/seite:2/c102">next</a>
        """
        articles = mod._extract_articles(html)
        self.assertEqual(len(articles), 2)
        self.assertTrue(mod._has_next_page(html))
        self.assertFalse(mod._has_next_page("<html></html>"))

    def test_extract_total_pages_variants(self):
        self.assertEqual(mod._extract_total_pages("1 - 25 von 46 Jobs"), 2)
        self.assertEqual(mod._extract_total_pages("Seite 2 von 9"), 9)
        self.assertEqual(
            mod._extract_total_pages('<a href="/s-jobs/seite:3/c102">3</a><a href="/s-jobs/seite:5/c102">5</a>'),
            5,
        )

    def test_parse_article_primary_and_secondary_markup(self):
        now = datetime(2026, 3, 1, 10, 0, 0)
        primary = """
        <article class="aditem" data-adid="123456789" data-href="/s-anzeige/job/123456789-280-7708">
          <h2><a>Senior Python Engineer</a></h2>
          <span class="icon-pin-gray"></span></i> 60311 Frankfurt am Main
          <span class="icon-calendar-open"></span></i> Heute, 12:34
          <p class="aditem-main--middle--description">Backend API, Homeoffice</p>
          <div class="text-module-oneline">ACME PRO GmbH</div>
        </article>
        """
        row1 = mod._parse_article(primary, now)
        self.assertIsNotNone(row1)
        self.assertEqual(row1.get("external_id"), "123456789")
        self.assertEqual(row1.get("company_name"), mod.KLEINANZEIGEN_UNKNOWN_COMPANY)
        self.assertEqual(row1.get("company_city"), "Frankfurt am Main")

        secondary = """
        <article data-adid='987654321'>
          <h2><a href='/s-anzeige/foobar/987654321-1-2'>Java Backend Developer</a></h2>
          <div class='aditem-main--top--left'>Berlin</div>
          <div class='aditem-main--top--right'>Gestern, 09:05</div>
          <p class='description'>Remote friendly</p>
          <div class='aditem-main--info'>Best Recruiters</div>
        </article>
        """
        row2 = mod._parse_article(secondary, now)
        self.assertIsNotNone(row2)
        self.assertEqual(row2.get("external_id"), "987654321")
        self.assertIn("/s-anzeige/foobar/987654321-1-2", row2.get("url") or "")
        self.assertEqual(row2.get("company_name"), mod.KLEINANZEIGEN_UNKNOWN_COMPANY)
        self.assertEqual(int(row2.get("is_remote") or 0), 1)

    def test_city_not_found_uses_countrywide_search_without_error(self):
        captured = {"urls": [], "finalize": None}
        old_session_local = mod.SessionLocal
        old_mark_started = mod.mark_source_run_started
        old_finalize = mod.finalize_source_run
        old_apply_runtime = mod.apply_runtime_filter_terms
        old_save_progress = mod.save_active_progress
        old_fetch_html = mod._fetch_search_html

        try:
            mod.SessionLocal = lambda: _DummyDB()
            mod.mark_source_run_started = lambda _db, _source, _started: object()
            mod.finalize_source_run = lambda _db, **kwargs: captured.__setitem__("finalize", kwargs)
            mod.apply_runtime_filter_terms = lambda _db: None
            mod.save_active_progress = lambda *_args, **_kwargs: None

            def _fake_fetch(url: str) -> str:
                captured["urls"].append(url)
                return "<html><body>No items</body></html>"

            mod._fetch_search_html = _fake_fetch

            result = mod.run_kleinanzeigen_ingest(
                keywords="python",
                city="CityThatDoesNotExist",
                radius_km=50,
                cities_file="",
            )
        finally:
            mod.SessionLocal = old_session_local
            mod.mark_source_run_started = old_mark_started
            mod.finalize_source_run = old_finalize
            mod.apply_runtime_filter_terms = old_apply_runtime
            mod.save_active_progress = old_save_progress
            mod._fetch_search_html = old_fetch_html

        self.assertTrue(result.get("ok"))
        self.assertEqual(result.get("error"), None)
        self.assertEqual(result.get("errors"), 0)
        self.assertTrue(any("/s-jobs/python/k0c102" in u for u in captured["urls"]))
        finalize_payload = captured.get("finalize") or {}
        params = finalize_payload.get("params") or {}
        self.assertEqual(params.get("city_resolution"), "de")
        self.assertIsNone(finalize_payload.get("last_error"))


if __name__ == "__main__":
    unittest.main()
