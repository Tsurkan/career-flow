from app.config import settings
from app.db import init_db
from app.services.ingest_kleinanzeigen import run_kleinanzeigen_ingest
from app.services.ingest_orchestrator import load_runtime_ingest_settings


def main() -> None:
    init_db()
    cfg = load_runtime_ingest_settings()["kleinanzeigen"]
    result = run_kleinanzeigen_ingest(
        keywords=cfg["keywords"],
        city=cfg["city"],
        radius_km=cfg["radius_km"],
        cities_file=str(settings.kleinanzeigen_cities_file),
        allow_remote_anywhere=True,
    )

    print("ok=%s" % result.get("ok"))
    if result.get("error"):
        print("error=%s" % result.get("error"))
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
