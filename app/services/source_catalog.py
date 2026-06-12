from __future__ import annotations

from typing import Callable, Optional

KNOWN_INGEST_SOURCES: tuple[str, ...] = (
    "stepstone_email",
    "indeed_email",
    "jooble",
    "arbeitnow",
    "kleinanzeigen",
    "ba",
)

KNOWN_DISCOVERY_SOURCES: tuple[str, ...] = KNOWN_INGEST_SOURCES

SOURCE_LABELS: dict[str, str] = {
    "ba": "Bundesagentur fur Arbeit",
    "jooble": "Jooble",
    "arbeitnow": "Arbeitnow",
    "kleinanzeigen": "Kleinanzeigen",
    "stepstone_email": "Stepstone (Gmail)",
    "indeed_email": "Indeed (Gmail)",
    "user_added": "Добавлено пользователем",
}

INGEST_SOURCE_ACTION_MAP: dict[str, str] = {
    "ba": "/ingest/ba",
    "jooble": "/ingest/jooble",
    "arbeitnow": "/ingest/arbeitnow",
    "kleinanzeigen": "/ingest/kleinanzeigen",
    "stepstone_email": "/ingest/gmail",
    "indeed_email": "/ingest/gmail",
}

INGEST_TASK_RUN_SOURCES: dict[str, tuple[str, ...]] = {
    "gmail": ("stepstone_email", "indeed_email"),
    "jooble": ("jooble",),
    "arbeitnow": ("arbeitnow",),
    "kleinanzeigen": ("kleinanzeigen",),
    "ba": ("ba",),
}

INGEST_ALL_TASK_ORDER: tuple[str, ...] = (
    "gmail",
    "jooble",
    "arbeitnow",
    "kleinanzeigen",
    "ba",
)

DEFAULT_ENABLED_INGEST_TASKS: tuple[str, ...] = INGEST_ALL_TASK_ORDER

SOURCE_GROUP_SPECS: tuple[dict[str, object], ...] = (
    {
        "key": "gmail_mailings",
        "label_key": "jobs.sources.gmail_group",
        "sources": ("stepstone_email", "indeed_email"),
        "action_url": "/ingest/gmail",
    },
    {
        "key": "jooble",
        "label_source": "jooble",
        "sources": ("jooble",),
        "action_url": "/ingest/jooble",
    },
    {
        "key": "arbeitnow",
        "label_source": "arbeitnow",
        "sources": ("arbeitnow",),
        "action_url": "/ingest/arbeitnow",
    },
    {
        "key": "kleinanzeigen",
        "label_source": "kleinanzeigen",
        "sources": ("kleinanzeigen",),
        "action_url": "/ingest/kleinanzeigen",
    },
    {
        "key": "ba",
        "label_source": "ba",
        "sources": ("ba",),
        "action_url": "/ingest/ba",
    },
    {
        "key": "user_added",
        "label_source": "user_added",
        "sources": ("user_added",),
        "action_url": "",
    },
)


def source_name(source: Optional[str]) -> str:
    key = (source or "").strip().lower()
    if not key:
        return ""
    return SOURCE_LABELS.get(key, source or key)


def ingest_task_run_sources(task_source: str) -> tuple[str, ...]:
    key = str(task_source or "").strip().lower()
    if not key:
        return tuple()
    return INGEST_TASK_RUN_SOURCES.get(key, (key,))


def normalize_enabled_ingest_tasks(values: list[str] | tuple[str, ...] | set[str] | None) -> list[str]:
    allowed = set(INGEST_ALL_TASK_ORDER)
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or ():
        key = str(raw or "").strip().lower()
        if not key or key not in allowed or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def ingest_all_task_sources(
    *,
    include_ba_it_100: bool,
    include_gmail: bool = True,
    enabled_tasks: list[str] | tuple[str, ...] | set[str] | None = None,
) -> list[str]:
    _ = include_ba_it_100
    enabled = set(normalize_enabled_ingest_tasks(enabled_tasks)) if enabled_tasks is not None else None
    out: list[str] = []
    for source in INGEST_ALL_TASK_ORDER:
        if enabled is not None and source not in enabled:
            continue
        if source == "gmail" and not include_gmail:
            continue
        out.append(source)
    return out


def resolve_run_sources_for_tasks(task_sources: list[str] | tuple[str, ...]) -> list[str]:
    known_order = {source: idx for idx, source in enumerate(KNOWN_INGEST_SOURCES)}
    run_sources: set[str] = set()
    for task_source in task_sources or []:
        run_sources.update(ingest_task_run_sources(task_source))
    return sorted(run_sources, key=lambda source: (known_order.get(source, 999), source))


def build_action_source_map(
    *,
    include_ba_it_100: bool,
    include_gmail: bool = True,
    enabled_tasks: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, list[str]]:
    _ = include_ba_it_100
    enabled = set(normalize_enabled_ingest_tasks(enabled_tasks)) if enabled_tasks is not None else None
    action_source_map = {
        "/ingest/all": resolve_run_sources_for_tasks(
            ingest_all_task_sources(
                include_ba_it_100=False,
                include_gmail=include_gmail,
                enabled_tasks=enabled_tasks,
            )
        ),
    }
    for source, action_url in INGEST_SOURCE_ACTION_MAP.items():
        task = "gmail" if source in {"stepstone_email", "indeed_email"} else source
        if enabled is not None and task not in enabled:
            continue
        if (not include_gmail) and source in {"stepstone_email", "indeed_email"}:
            continue
        action_source_map.setdefault(action_url, [])
        action_source_map[action_url].append(source)
    return action_source_map


def build_source_group_specs(
    *,
    include_ba_it_100: bool,
    include_gmail: bool = True,
    enabled_tasks: list[str] | tuple[str, ...] | set[str] | None = None,
    translate: Callable[[str], str] | None = None,
) -> list[dict[str, object]]:
    _ = include_ba_it_100
    t = translate or (lambda key: key)
    enabled = set(normalize_enabled_ingest_tasks(enabled_tasks)) if enabled_tasks is not None else None
    specs: list[dict[str, object]] = []
    for raw in SOURCE_GROUP_SPECS:
        key = str(raw.get("key") or "")
        task = "gmail" if key == "gmail_mailings" else key
        if enabled is not None and task not in enabled:
            continue
        if key == "gmail_mailings" and not include_gmail:
            continue
        label_key = str(raw.get("label_key") or "").strip()
        if label_key:
            label = t(label_key)
        else:
            label = source_name(str(raw.get("label_source") or raw.get("key") or ""))
        raw_sources = raw.get("sources")
        sources = list(raw_sources) if isinstance(raw_sources, (list, tuple, set)) else []
        specs.append(
            {
                "key": str(raw.get("key") or ""),
                "label": label,
                "sources": sources,
                "action_url": str(raw.get("action_url") or ""),
            }
        )
    return specs


def build_jobs_page_source_config(
    *,
    include_ba_it_100: bool,
    include_gmail: bool = True,
    enabled_tasks: list[str] | tuple[str, ...] | set[str] | None = None,
    translate: Callable[[str], str] | None = None,
) -> dict[str, object]:
    _ = include_ba_it_100
    enabled = set(normalize_enabled_ingest_tasks(enabled_tasks)) if enabled_tasks is not None else None
    source_action_map = {}
    for source, action_url in INGEST_SOURCE_ACTION_MAP.items():
        task = "gmail" if source in {"stepstone_email", "indeed_email"} else source
        if enabled is not None and task not in enabled:
            continue
        if (not include_gmail) and source in {"stepstone_email", "indeed_email"}:
            continue
        source_action_map[source] = action_url
    return {
        "source_label_map": dict(SOURCE_LABELS),
        "source_action_map": source_action_map,
        "action_source_map": build_action_source_map(
            include_ba_it_100=include_ba_it_100,
            include_gmail=include_gmail,
            enabled_tasks=enabled_tasks,
        ),
        "source_group_specs": build_source_group_specs(
            include_ba_it_100=include_ba_it_100,
            include_gmail=include_gmail,
            enabled_tasks=enabled_tasks,
            translate=translate,
        ),
    }
