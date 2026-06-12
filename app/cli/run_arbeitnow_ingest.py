from app.config import settings
from app.db import init_db
from app.services.ingest_arbeitnow import run_arbeitnow_ingest
from app.services.ingest_orchestrator import load_runtime_ingest_settings


def main() -> None:
    init_db()
    cfg = load_runtime_ingest_settings()["arbeitnow"]

    result = run_arbeitnow_ingest(
        page_size=settings.arbeitnow_page_size,
        max_pages=settings.arbeitnow_max_pages,
        city=cfg["city"],
        city_targets=cfg["city_targets"],
        radius_km=cfg["radius_km"],
        keywords=cfg["keywords"],
        allow_remote_anywhere=True,
    )

    if result.get("errors"):
        print("Errors:")
        for e in result.get("error_samples") or []:
            print(f"- {e}")
        print("")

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
