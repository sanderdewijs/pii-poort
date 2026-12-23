"""Unittests voor de labelregel-herscan (``app/label_rescan.py``).

Puur positioneel, zonder spaCy: deze tests leggen het contract uit
``docs/labelregel-namen-ontwerp.md`` §4 vast. Of het gat in het echte
servicepad dicht is, toetst ``tests/test_labelregel_namen.py``.
"""

from __future__ import annotations

import pytest

from app import label_rescan
from app.caps_rescan import CAPS_DENYLIST
from app.label_rescan import (
    RECOGNIZER_NAME,
    SCORE,
    label_rescan_enabled,
    rescan_labels,
)
from app.name_extend import NAME_STOPWORDS
from app.pseudonymizer import _NER_RECOGNIZERS


def names(text: str, entities: list[str] | None = None, threshold: float = 0.4) -> list[str]:
    return [text[r.start : r.end] for r in rescan_labels(text, entities, threshold)]


def record(line: str) -> str:
    return f"Reanimatie ja\n{line}\nKunstmatige beademing ja\n"


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Verificatie door: Kalka Smit", "Kalka Smit"),
        ("Uitgevoerd door: Femke van der Berg", "Femke van der Berg"),
        ("Behandelaar: J.P. de Vries", "J.P. de Vries"),
        ("Behandelaar: J. Smit", "J. Smit"),
        ("Aanvrager: Anna van den Heuvel-Jansen", "Anna van den Heuvel-Jansen"),
        ("Verwijzer: KALKA SMIT", "KALKA SMIT"),
        ("  verificatie DOOR :  Kalka Smit", "Kalka Smit"),
        ("Behandelend arts: Kalka Smit", "Kalka Smit"),
    ],
)
def test_naam_achter_het_label(line: str, expected: str) -> None:
    assert names(record(line)) == [expected]


def test_nooit_over_een_regeleinde() -> None:
    """De kern van het verschil met name_extend: de regel eindigt, de naam ook."""
    assert names("Verificatie door: Kalka Smit\nKunstmatige beademing ja\n") == ["Kalka Smit"]
    assert names("Verificatie door:\nKalka Smit\n") == []


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Verificatie door: Kalka Smit, verpleegkundige", "Kalka Smit"),
        ("Verificatie door: Kalka Smit; 12-03-2024", "Kalka Smit"),
        ("Verificatie door: Kalka Smit (IC)", "Kalka Smit"),
        ("Verificatie door: Kalka Smit 12-03-2024", "Kalka Smit"),
        ("Verificatie door: Kalka Smit.", "Kalka Smit"),
        ("Verificatie door: Kalka Smit verpleegkundige", "Kalka Smit"),
    ],
)
def test_de_naam_stopt_waar_de_waarde_ophoudt_een_naam_te_zijn(line: str, expected: str) -> None:
    assert names(record(line)) == [expected]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Behandelaar: mw. Nova Hoekstra", "Nova Hoekstra"),
        ("Behandelaar: dr. Kalka Smit", "Kalka Smit"),
        ("Behandelaar: prof. dr. Kalka Smit", "Kalka Smit"),
        ("Behandelaar: Drs Kalka Smit", "Kalka Smit"),
        ("Behandelaar: de heer Kalka Smit", "Kalka Smit"),
        ("Behandelaar: dhr. J. Smit", "J. Smit"),
    ],
)
def test_titel_valt_buiten_de_span(line: str, expected: str) -> None:
    assert names(record(line)) == [expected]


@pytest.mark.parametrize(
    "value",
    [
        "Huisarts",
        "afdeling Cardiologie",
        "Cardiologie",
        "Dermatologie",
        "Maag-darm-leverarts",
        "Kinderarts",
        "Laboratorium Klinische Chemie",
        "Spoedeisende Hulp",
        "Polikliniek Interne",
        "patiënt en echtgenoot",
        "ja",
        "12-03-2024",
        "",
    ],
)
def test_geen_naam_geen_span(value: str) -> None:
    assert names(record(f"Behandelaar: {value}")) == []


@pytest.mark.parametrize("surname", ["Aarts", "Zwarts", "Gerarts", "Reinaarts"])
def test_achternamen_op_arts_komen_erdoor(surname: str) -> None:
    """De specialismerem kent geen kaal ``-arts``: deze namen moeten een span krijgen."""
    assert names(record(f"Verificatie door: Kalka {surname}")) == [f"Kalka {surname}"]
    assert names(record(f"Behandelaar: {surname}")) == [surname]


@pytest.mark.parametrize(
    "line",
    [
        "Veroorzaakt door: Kalka Smit",
        "Beleid op: Kalka Smit",
        "Notitie Verificatie door: Kalka Smit",
        "Verificatie door Kalka Smit",
    ],
)
def test_alleen_gesloten_labels_aan_het_begin_van_de_regel(line: str) -> None:
    assert names(record(line)) == []


def test_meerdere_labelregels() -> None:
    text = "Verificatie door: Kalka Smit\nBehandelaar: Nova Hoekstra\n"
    assert names(text) == ["Kalka Smit", "Nova Hoekstra"]


def test_hooguit_drie_naamwoorden() -> None:
    assert names(record("Behandelaar: Anna Maria Kalka Smit")) == ["Anna Maria Kalka"]


def test_resultaatvorm() -> None:
    [result] = rescan_labels(record("Verificatie door: Kalka Smit"), None, 0.4)
    assert result.entity_type == "PERSON"
    assert result.score == SCORE
    assert result.recognition_metadata == {"recognizer_name": RECOGNIZER_NAME}


def test_respecteert_entiteiten_en_drempel() -> None:
    text = record("Verificatie door: Kalka Smit")
    assert names(text, entities=["EMAIL_ADDRESS"]) == []
    assert names(text, entities=["PERSON"]) == ["Kalka Smit"]
    assert names(text, threshold=0.9) == []


def test_heeft_ner_prioriteit() -> None:
    """Een onbekende naam wordt regex-laag en wint dan van álle spaCy-spans."""
    assert RECOGNIZER_NAME in _NER_RECOGNIZERS


def test_woordenlijsten_hergebruikt_niet_gekopieerd() -> None:
    assert label_rescan.NAME_STOPWORDS is NAME_STOPWORDS
    assert label_rescan.CAPS_DENYLIST is CAPS_DENYLIST
    assert not (label_rescan.SPECIALISM_WORDS & NAME_STOPWORDS), "dubbel onderhoud"


def test_schakelaar(monkeypatch) -> None:
    monkeypatch.delenv("PII_LABEL_RESCAN_ENABLED", raising=False)
    assert label_rescan_enabled() is True
    monkeypatch.setenv("PII_LABEL_RESCAN_ENABLED", "false")
    assert label_rescan_enabled() is False


def test_schakelaar_uit_in_het_servicepad(monkeypatch) -> None:
    """Uit betekent: analyze_text roept de pas niet aan."""
    from app import analyzer as analyzer_module

    calls: list[str] = []
    monkeypatch.setenv("PII_LABEL_RESCAN_ENABLED", "false")
    monkeypatch.setattr(analyzer_module, "rescan_labels", lambda *a: calls.append("x") or [])

    class Stub:
        def analyze(self, **kwargs):
            return []

    for env in ("PII_CAPS_RESCAN_ENABLED", "PII_INITIALS_RESCAN_ENABLED",
                "PII_URLDECODE_RESCAN_ENABLED"):
        monkeypatch.setenv(env, "false")
    analyzer_module.analyze_text(Stub(), record("Verificatie door: Kalka Smit"), None, 0.4)
    assert calls == []
    monkeypatch.setenv("PII_LABEL_RESCAN_ENABLED", "true")
    analyzer_module.analyze_text(Stub(), record("Verificatie door: Kalka Smit"), None, 0.4)
    assert calls == ["x"]
