from app.config import settings
from app.db import init_db, SessionLocal
from app.services.ingest_jooble import run_jooble_ingest
from app.services.user_search_settings import load_active_user_search_settings


def main() -> None:
    init_db()
    with SessionLocal() as db:
        user_cfg = load_active_user_search_settings(db)
        cfg = {
            "keywords": str(user_cfg.get("keywords") or "").strip(),
            "location": str(user_cfg.get("city") or "").strip(),
            "radius_km": int(user_cfg.get("radius_km") or 0),
        }

    result = run_jooble_ingest(
        keywords=cfg["keywords"],
        location=cfg["location"],
        radius_km=cfg["radius_km"],
        page_size=settings.jooble_page_size,
        max_pages=settings.jooble_max_pages,
        api_key=settings.jooble_api_key,
    )

    print("ok=%s" % result.get("ok"))
    if result.get("error"):
        print("error=%s" % result.get("error"))

    if result.get("errors"):
        print("Errors:")
        for e in result.get("error_samples") or []:
            print(f"- {e}")
        print("")

    total_count = result.get("totalCount")
    if total_count is not None:
        print("totalCount=%s" % total_count)

    print("Result:")
    print(
        "fetched=%s created=%s updated=%s errors=%s"
        % (
            result.get("fetched"),
            result.get("created"),
            result.get("updated"),
            result.get("errors"),
        )
    )


if __name__ == "__main__":
    main()
