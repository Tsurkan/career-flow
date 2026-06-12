from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ListDefaults:
    applications_pipeline_page_size: int = 20
    jobs_feed_page_size: int = 20
    jobs_lifecycle_page_size: int = 20
    profile_unclear_phrases_limit: int = 80
    source_status_top_cities_limit: int = 50


LIST_DEFAULTS = ListDefaults()
