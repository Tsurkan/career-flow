from __future__ import annotations


MANUAL_FORM_FIELDS = (
    "bewerbungsdatum",
    "unternehmen_name",
    "unternehmen_city",
    "stellenbeschreibung_title",
    "link",
    "ansprechpartner_name",
    "ansprechpartner_kontakt",
    "art_der_bewerbung",
    "ergebnis",
)


def collect_manual_form_payload(form) -> dict[str, str]:
    return {key: (form.get(key, "") or "").strip() for key in MANUAL_FORM_FIELDS}


def manual_form_state_from_args(args, *, now_date_iso: str) -> dict[str, object]:
    form_values: dict[str, str] = {
        "bewerbungsdatum": (args.get("manual_bewerbungsdatum") or "").strip() or now_date_iso,
        "unternehmen_name": (args.get("manual_unternehmen_name") or "").strip(),
        "unternehmen_city": (args.get("manual_unternehmen_city") or "").strip(),
        "stellenbeschreibung_title": (args.get("manual_stellenbeschreibung_title") or "").strip(),
        "link": (args.get("manual_link") or "").strip(),
        "ansprechpartner_name": (args.get("manual_ansprechpartner_name") or "").strip(),
        "ansprechpartner_kontakt": (args.get("manual_ansprechpartner_kontakt") or "").strip(),
        "art_der_bewerbung": (args.get("manual_art_der_bewerbung") or "").strip() or "4",
        "ergebnis": (args.get("manual_ergebnis") or "").strip(),
    }
    return {
        "open": (args.get("open_manual") or "").strip() == "1",
        "values": form_values,
    }
