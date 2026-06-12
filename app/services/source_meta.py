from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Any, Optional


def _load_meta(raw: Optional[str]) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def merge_source_meta_json(
    existing_json: Optional[str],
    source: str,
    source_meta: Optional[dict[str, Any]],
) -> Optional[str]:
    key = (source or "").strip().lower()
    if not key or not source_meta:
        return existing_json

    clean: dict[str, Any] = {}
    for k, v in source_meta.items():
        if v is None:
            continue
        if isinstance(v, str):
            s = v.strip()
            if not s:
                continue
            clean[k] = s
        else:
            clean[k] = v

    if not clean:
        return existing_json

    merged = _load_meta(existing_json)
    prev = merged.get(key)
    if isinstance(prev, dict):
        prev.update(clean)
        merged[key] = prev
    else:
        merged[key] = clean
    return json.dumps(merged, ensure_ascii=False)
