from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def js_call_args(path: str, fn_name: str) -> set[str]:
    text = (ROOT / path).read_text(encoding="utf-8")
    return set(re.findall(rf'\b{re.escape(fn_name)}\("([^"]+)"\)', text))


def dataset_key_to_attr(key: str) -> str:
    return "data-" + re.sub(r"(?<!^)([A-Z])", r"-\1", key).lower()
