import hashlib
import re
from typing import Optional


def norm_text(s: Optional[str]) -> str:
    if not s:
        return ""
    return re.sub(r"\s+", " ", s).strip()


def make_fingerprint(
    company: str,
    title: str,
) -> str:
    # Global dedup: canonical job identity is company + title.
    base = f"{norm_text(company).lower()}|{norm_text(title).lower()}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()
