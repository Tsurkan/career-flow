from __future__ import annotations

from app.services.text_normalization import best_text_variant, normalize_for_match


def test_best_text_variant_repairs_common_utf8_mojibake():
    source = "Pers\u00f6nliche Daten"
    mojibake = source.encode("utf-8").decode("cp1251")

    repaired = best_text_variant(mojibake)

    assert source in repaired


def test_best_text_variant_repairs_latin1_utf8_mojibake():
    source = "Pers\u00f6nliche Daten"
    mojibake = source.encode("utf-8").decode("latin1")

    repaired = best_text_variant(mojibake)

    assert source in repaired


def test_best_text_variant_repairs_cyrillic_utf8_mojibake():
    source = "\u0420\u0430\u0437\u0440\u0430\u0431\u043e\u0442\u0447\u0438\u043a Python"
    mojibake = source.encode("utf-8").decode("cp1251")

    repaired = best_text_variant(mojibake)

    assert source in repaired


def test_normalize_for_match_is_diacritic_insensitive():
    assert normalize_for_match("  F\u00e4higkeiten  ") == "fahigkeiten"


def test_normalize_for_match_maps_sharp_s_to_ss():
    assert normalize_for_match("Stra\u00dfe") == "strasse"
