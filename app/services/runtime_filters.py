from __future__ import annotations

from app.services.filter_profiles import load_active_filter_terms
from app.services.scoring import set_runtime_filter_terms


def apply_runtime_filter_terms(db) -> dict[str, object]:
    terms = load_active_filter_terms(db)
    set_runtime_filter_terms(
        exclude_terms=terms.get("exclude_terms"),
        exclude_partial_terms=terms.get("exclude_partial_terms"),
        score_bonus_terms=terms.get("score_bonus_terms"),
        score_penalty_terms=terms.get("score_penalty_terms"),
    )
    return terms
