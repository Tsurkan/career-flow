from urllib.parse import urlencode

from app.config import settings
from app.db import SessionLocal, init_db
from app.services.ba_settings import (
    compute_ba_days,
    get_ba_source_run,
)
from app.services.ingest_ba import run_ba_ingest, BA_BASE
from app.services.user_search_settings import load_active_user_search_settings


def _get_ba_settings_from_db() -> dict:
    with SessionLocal() as db:
        sr = get_ba_source_run(db)
        user_cfg = load_active_user_search_settings(db)
        cfg = {
            "city": str(user_cfg.get("city") or "").strip(),
            "radius_km": int(user_cfg.get("radius_km") or 0),
            "keywords": str(user_cfg.get("keywords") or "").strip(),
            "page_size": int(settings.ba_page_size),
        }
        cfg["days"] = compute_ba_days(
            sr,
            cfg["city"],
            cfg["radius_km"],
            cfg["keywords"],
        )
        return cfg


def main() -> None:
    init_db()
    cfg = _get_ba_settings_from_db()

    params = {
        "page": 1,
        "size": cfg["page_size"],
        "angebotsart": 1,
        "veroeffentlichtseit": cfg["days"],
    }
    if cfg["city"]:
        params["wo"] = cfg["city"]
    if cfg["radius_km"] and cfg["city"]:
        params["umkreis"] = cfg["radius_km"]
    if cfg["keywords"]:
        params["was"] = cfg["keywords"]
    result = run_ba_ingest(
        city=cfg["city"],
        radius_km=cfg["radius_km"],
        page_size=cfg["page_size"],
        days=cfg["days"],
        keywords=cfg["keywords"],
    )

    print("BA request sample:")
    total_pages = 1
    try:
        max_results = int(result.get("maxErgebnisse") or 0)
        if max_results > 0 and cfg["page_size"] > 0:
            total_pages = (max_results + cfg["page_size"] - 1) // cfg["page_size"]
    except Exception:
        total_pages = 1
    params["page"] = total_pages
    print("page=%s:" % total_pages)
    print(f"{BA_BASE}?{urlencode(params)}")
    print("Pages: 1..%s | size=%s" % (total_pages, cfg["page_size"]))
    print("")

    if result.get("errors"):
        print("Errors:")
        for e in result.get("error_samples") or []:
            print(f"- {e}")
        print("")

    max_results = result.get("maxErgebnisse") or result.get("max_results")
    if max_results is not None:
        print("maxErgebnisse=%s" % max_results)

    print("Result:")
    print(f"fetched={result.get('fetched')} created={result.get('created')} updated={result.get('updated')} errors={result.get('errors')}")


if __name__ == "__main__":
    main()
