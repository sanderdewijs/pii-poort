"""Unittests voor de regelgrensknip (``app/line_trim.py``).

Puur positioneel, zonder spaCy: het contract uit
``docs/regelgrens-overredactie-ontwerp.md`` §3. Of de knip in het echte
servicepad werkt, toetst ``tests/test_regelgrens_overredactie.py``.
"""

from __future__ import annotations

import logging

from presidio_analyzer import RecognizerResult

from app import line_trim
from app.line_trim import (
    line_is_only_a_name,
    line_trim_enabled,
    starts_in_label_value,
    trim_line_spans,
    trimmed_end,
)


def result(text: str, part: str, recognizer: str = "SpacyRecognizer", typ: str = "PERSON"):
    start = text.index(part)
    return RecognizerResult(
        entity_type=typ,
        start=start,
        end=start + len(part),
        score=0.85,
        analysis_explanation=None,
        recognition_metadata={"recognizer_name": recognizer},
    )


def trimmed(text: str, part: str, **kw) -> str:
    [out] = trim_line_spans(text, [result(text, part, **kw)])
    return text[out.start : out.end]


REC = "Verificatie door: Anna Zwiersen\nKunstmatige beademing ja\nBeleid op: reanimatie nee\n"


def test_knipt_aan_het_regeleinde() -> None:
    assert trimmed(REC, "Anna Zwiersen\nKunstmatige") == "Anna Zwiersen"


def test_knipt_ook_over_twee_regels() -> None:
    assert trimmed(REC, "Zwiersen\nKunstmatige beademing ja\nBeleid") == "Zwiersen"


def test_elk_ner_type_en_elke_ner_recognizer() -> None:
    assert trimmed(REC, "Zwiersen\nKunstmatige", typ="LOCATION") == "Zwiersen"
    assert trimmed(REC, "Zwiersen\nKunstmatige", recognizer="PersonSpanExtender") == "Zwiersen"
    assert trimmed(REC, "Zwiersen\nKunstmatige", recognizer="unknown") == "Zwiersen"


def test_regex_laag_blijft_onaangeroerd() -> None:
    """Een adresregex over twee regels is daar correct."""
    part = "Anna Zwiersen\nKunstmatige"
    assert trimmed(REC, part, recognizer="DutchStreetAddressRecognizer") == part


def test_afgebroken_naam_loopt_door() -> None:
    text = "Verificatie door: Femke\nZwiersen\nKunstmatige beademing ja\n"
    assert trimmed(text, "Femke\nZwiersen") == "Femke\nZwiersen"
    assert trimmed(text, "Femke\nZwiersen\nKunstmatige") == "Femke\nZwiersen"


def test_naam_gevolgd_door_iets_anders_telt_als_naam() -> None:
    text = "Behandelaar: Femke\nZwiersen, geb. 1968\nReanimatie nee\n"
    assert trimmed(text, "Femke\nZwiersen") == "Femke\nZwiersen"


def test_geaccepteerd_faalgeval() -> None:
    """Ontwerp §4: afgebroken naam achter een label, gevolgd door lopende tekst."""
    text = "Verificatie door: Femke\nZwiersen belde terug\n"
    assert trimmed(text, "Femke\nZwiersen") == "Femke"


def test_buiten_de_labellijst_niets() -> None:
    for text in (
        "Besproken met: Anna Zwiersen\nKunstmatige beademing ja\n",
        "contact met de bewindvoerder van Femke\nZwiersen over de regeling",
        "Notitie Verificatie door: Anna Zwiersen\nKunstmatige beademing ja\n",
    ):
        part = text[text.index("Anna") if "Anna" in text else text.index("Femke") :]
        part = part[: part.index("\n") + 12]
        assert trimmed(text, part) == part, text


def test_span_die_voor_de_waarde_begint_blijft() -> None:
    """Alleen spans die ín de waarde beginnen; niet een span over het label zelf."""
    part = "Verificatie door: Anna Zwiersen\nKunstmatige"
    assert trimmed(REC, part) == part


def test_span_zonder_regeleinde_blijft_hetzelfde_object() -> None:
    r = result(REC, "Anna Zwiersen")
    assert trim_line_spans(REC, [r]) == [r]


def test_geknipte_span_is_herkenbaar() -> None:
    original = result(REC, "Anna Zwiersen\nKunstmatige")
    [out] = trim_line_spans(REC, [original])
    assert out.recognition_metadata["line_trimmed"] is True
    assert out.recognition_metadata["original_end"] == original.end
    assert out.recognition_metadata["recognizer_name"] == "SpacyRecognizer"
    assert out.score == original.score and out.entity_type == original.entity_type


def test_telt_in_de_log(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.line_trim"):
        trim_line_spans(REC, [result(REC, "Anna Zwiersen\nKunstmatige")])
    assert "1 span(s) geknipt" in caplog.text
    assert "Zwiersen" not in caplog.text, "geen tekst in de log"


def test_faalt_open(monkeypatch, caplog) -> None:
    """Een fout in de knip levert de ongeknipte spans op, luid in de log."""

    def stuk(*_):
        raise RuntimeError("kapot")

    monkeypatch.setattr(line_trim, "_trim", stuk)
    r = result(REC, "Anna Zwiersen\nKunstmatige")
    with caplog.at_level(logging.WARNING, logger="app.line_trim"):
        assert trim_line_spans(REC, [r]) == [r]
    assert "line_trim faalde" in caplog.text


def test_hulpfuncties() -> None:
    assert starts_in_label_value(REC, REC.index("Anna"))
    assert not starts_in_label_value(REC, REC.index("Verificatie"))
    assert not starts_in_label_value(REC, REC.index("Kunstmatige"))
    assert not line_is_only_a_name(REC, REC.index("\n"))
    assert line_is_only_a_name("a\nZwiersen\n", 1)
    assert line_is_only_a_name("a\nZwiersen.", 1)
    assert not line_is_only_a_name("a\n\nZwiersen", 1)
    assert trimmed_end("Verificatie door: Anna  \nX y", 18, 26) == 22


def test_schakelaar(monkeypatch) -> None:
    monkeypatch.delenv("PII_LINE_TRIM_ENABLED", raising=False)
    assert line_trim_enabled() is True
    monkeypatch.setenv("PII_LINE_TRIM_ENABLED", "false")
    assert line_trim_enabled() is False


def test_schakelaar_uit_in_het_servicepad(monkeypatch) -> None:
    from app import analyzer as analyzer_module

    calls: list[str] = []
    monkeypatch.setattr(
        analyzer_module, "trim_line_spans", lambda text, results: calls.append("x") or results
    )
    for env in ("PII_CAPS_RESCAN_ENABLED", "PII_INITIALS_RESCAN_ENABLED",
                "PII_URLDECODE_RESCAN_ENABLED"):
        monkeypatch.setenv(env, "false")

    class Stub:
        def analyze(self, **kwargs):
            return []

    monkeypatch.setenv("PII_LINE_TRIM_ENABLED", "false")
    analyzer_module.analyze_text(Stub(), REC, None, 0.4)
    assert calls == []
    monkeypatch.setenv("PII_LINE_TRIM_ENABLED", "true")
    analyzer_module.analyze_text(Stub(), REC, None, 0.4)
    assert calls == ["x"]
