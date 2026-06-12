import unittest

import app.web.routes.jobs as jobs_routes
from app.services.source_catalog import (
    build_jobs_page_source_config,
    ingest_all_task_sources,
    resolve_run_sources_for_tasks,
    source_name,
)


class SourceCatalogTest(unittest.TestCase):
    def test_source_name_uses_catalog_or_raw_source(self):
        self.assertEqual(source_name("ba"), "Bundesagentur fur Arbeit")
        self.assertEqual(source_name("user_added"), "Добавлено пользователем")
        self.assertEqual(source_name("custom_source"), "custom_source")

    def test_ingest_all_tasks_constant_without_ba_it(self):
        without_ba_it = ingest_all_task_sources(include_ba_it_100=False)
        with_ba_it = ingest_all_task_sources(include_ba_it_100=True)

        self.assertNotIn("ba_it_100km", without_ba_it)
        self.assertNotIn("ba_it_100km", with_ba_it)
        self.assertEqual(without_ba_it, with_ba_it)

    def test_resolve_run_sources_for_tasks_expands_aliases(self):
        run_sources = resolve_run_sources_for_tasks(["ba", "gmail", "jooble"])
        self.assertEqual(run_sources, ["stepstone_email", "indeed_email", "jooble", "ba"])

    def test_jobs_page_source_config_has_no_ba_it_entries(self):
        cfg = build_jobs_page_source_config(include_ba_it_100=False)

        self.assertNotIn("ba_it_100km", cfg["source_action_map"])
        self.assertNotIn("ba_it_100km", cfg["action_source_map"]["/ingest/all"])
        group_keys = {str(item.get("key") or "") for item in cfg["source_group_specs"]}
        self.assertNotIn("ba_it_100km", group_keys)

    def test_catalog_excludes_gmail_entries_when_disabled(self):
        tasks = ingest_all_task_sources(include_ba_it_100=False, include_gmail=False)
        self.assertNotIn("gmail", tasks)

        cfg = build_jobs_page_source_config(include_ba_it_100=False, include_gmail=False)
        self.assertNotIn("stepstone_email", cfg["source_action_map"])
        self.assertNotIn("indeed_email", cfg["source_action_map"])
        self.assertNotIn("stepstone_email", cfg["action_source_map"]["/ingest/all"])
        self.assertNotIn("indeed_email", cfg["action_source_map"]["/ingest/all"])

    def test_catalog_limits_ingest_all_to_enabled_tasks(self):
        tasks = ingest_all_task_sources(
            include_ba_it_100=False,
            include_gmail=True,
            enabled_tasks=["ba", "jooble"],
        )
        self.assertEqual(tasks, ["jooble", "ba"])

        cfg = build_jobs_page_source_config(
            include_ba_it_100=False,
            include_gmail=True,
            enabled_tasks=["ba", "jooble"],
        )
        self.assertEqual(cfg["action_source_map"]["/ingest/all"], ["jooble", "ba"])
        self.assertNotIn("kleinanzeigen", cfg["source_action_map"])

    def test_jobs_page_source_config_has_no_ba_it_entries_even_if_enabled(self):
        cfg = build_jobs_page_source_config(include_ba_it_100=True)

        self.assertNotIn("ba_it_100km", cfg["source_action_map"])
        self.assertNotIn("ba_it_100km", cfg["action_source_map"]["/ingest/all"])
        group_keys = {str(item.get("key") or "") for item in cfg["source_group_specs"]}
        self.assertNotIn("ba_it_100km", group_keys)

    def test_jobs_route_page_config_uses_catalog(self):
        cfg = jobs_routes._jobs_page_config(include_ba_it_100=False)

        self.assertIn("source_action_map", cfg)
        self.assertNotIn("ba_it_100km", cfg["source_action_map"])
        self.assertIn("messages", cfg)
        self.assertIn("storage", cfg)


if __name__ == "__main__":
    unittest.main()
