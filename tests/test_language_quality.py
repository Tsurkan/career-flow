from app.services.language_quality import evaluate_de_text_quality


def test_de_quality_reports_long_sentence_and_repeated_weak_phrase():
    text = (
        "Mit großem Interesse bewerbe ich mich. "
        "Mit großem Interesse möchte ich betonen, dass ich in dieser Position aufgrund meiner Erfahrung "
        "mit verschiedenen technischen und organisatorischen Aufgabenbereichen sowie meiner Motivation "
        "für zuverlässige Softwareentwicklung, sorgfältige Abstimmung, klare Dokumentation, stabile Lieferprozesse "
        "und belastbare Kommunikation über mehrere Teams hinweg einen Beitrag leisten kann."
    )

    report = evaluate_de_text_quality(text)

    codes = [issue["code"] for issue in report["issues"]]
    assert "repeated_weak_phrase" in codes
    assert "sentence_too_long" in codes


def test_de_quality_checker_off_is_explicit_without_dependency():
    report = evaluate_de_text_quality("Guter kurzer Satz.", optional_checker_enabled=False)

    assert report["checker"] == {"enabled": False, "available": False}
    assert report["ok"] is True
