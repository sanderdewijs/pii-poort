"""Guardtests voor het relatiewoordfilter op ``/v1/verify``.

Ontwerp: ``docs/verify-relatiewoord-filter-ontwerp.md``. Het filter laat
GLiNER-vermoedens vallen in de poort zelf. Dat is een uitzondering op "lagen
zijn additief", en zo'n uitzondering vraagt een test dat er niets extra lekt.
Dat is wat dit bestand vooral doet: het legt vast wat er moet blíjven staan.

Het precedent staat in ``shadowlab/review.py`` (``UNSAFE_FILTER_CATEGORIES``):
een ruisregel die zocht naar een relatiewoord ergens in de span, verborg
"mijn moeder <naam>". De regel hier vraagt daarom of de span uit níets
anders bestaat, en kijkt daarna nog naar het woord erachter.

Geen GLiNER-model nodig. De buurtoets gebruikt wel de spaCy-vocab; die is een
kernafhankelijkheid, dus deze tests zijn niet gated.
"""

from __future__ import annotations

import base64
import logging

import pytest
import spacy
from fastapi.testclient import TestClient

from app.gliner_scan import (
    DEFAULT_VERIFY_RELATION_FILTER_ENABLED,
    GlinerFinding,
    verify_relation_filter_enabled,
)
from app.recognizers.nl_gliner import GLINER_DENYLIST
from app.relation_filter import (
    RELATION_TERMS,
    filter_relation_suspicions,
    is_relation_only,
    is_relation_suspicion,
)


@pytest.fixture(scope="module")
def vocab():
    return spacy.load("nl_core_news_lg").vocab


def _span(text: str, needle: str) -> tuple[int, int]:
    start = text.index(needle)
    return start, start + len(needle)


def _drops(text: str, needle: str, vocab, entity_type: str = "PERSON") -> bool:
    start, end = _span(text, needle)
    return is_relation_suspicion(text, start, end, entity_type, vocab)


# --------------------------------------------------------------- R2: de span


@pytest.mark.parametrize(
    "span",
    ["mijn man", "Mijn moeder", "onze zoon", "m'n vader", "de partner", "moeder van mij"],
)
def test_span_van_alleen_relatiewoord(span: str) -> None:
    assert is_relation_only(span)


@pytest.mark.parametrize(
    "span",
    [
        "mijn moeder Annie",
        "mijn man piet",
        "mijn lieve vrouw",
        "mijn man ###############",
        "zoon Jansen",
        "mijn man 2",
        "mijn, man",
        "mijn mijn man",
        "",
    ],
)
def test_span_met_iets_anders_blijft(span: str) -> None:
    assert not is_relation_only(span)


def test_regressie_tegen_het_ruisfilter_precedent() -> None:
    """Elke span met een relatiewoord én een woord daarbuiten blijft staan.

    Precies de vorm die ``RX_RELATIE`` (``search`` op de hele span) verborg.
    """
    for term in sorted(RELATION_TERMS):
        for extra in ("Annie", "piet", "de Vries", "Jansen-Bakker"):
            assert not is_relation_only(f"mijn {term} {extra}"), (term, extra)
            assert not is_relation_only(f"{extra} {term}"), (term, extra)


# --------------------------------------------------------------- R3: de buur


@pytest.mark.parametrize(
    "text",
    [
        "Gisteren kwam mijn man Piet langs.",
        "Gisteren kwam mijn man, Piet, langs.",
        "gisteren kwam mijn man annie ophalen",  # voornamenlijst, kleine letter
        "gisteren kwam mijn man piet langs",  # niet in de lijst, geen gewoon woord
        "gisteren kwam mijn man jansen langs",
    ],
)
def test_naam_achter_de_span_houdt_het_vermoeden(text: str, vocab) -> None:
    assert not _drops(text, "mijn man", vocab)


@pytest.mark.parametrize(
    "text, needle",
    [
        ("Mijn man heeft koorts.", "Mijn man"),
        ("Sinds mei is mijn vader is moe.", "mijn vader"),
        ("We zagen onze zoon. Graag hoor ik meer.", "onze zoon"),
        ("Mijn moeder(70 jaar) ook.", "Mijn moeder"),
        ("door mijn man, van de griep", "mijn man"),
        ("Mijn man. Hij is ziek.", "Mijn man"),
        ("over mijn man", "mijn man"),
        ("mijn man\nheeft gebeld", "mijn man"),
    ],
)
def test_gewoon_woord_of_leesteken_erna_laat_vallen(text: str, needle: str, vocab) -> None:
    assert _drops(text, needle, vocab)


def test_zonder_vocab_valt_niets_weg() -> None:
    text = "Mijn man heeft koorts."
    start, end = _span(text, "Mijn man")
    assert not is_relation_suspicion(text, start, end, "PERSON", None)


def test_zonder_voornamenlijst_valt_niets_weg(vocab) -> None:
    text = "Mijn man heeft koorts."
    start, end = _span(text, "Mijn man")
    assert not is_relation_suspicion(text, start, end, "PERSON", vocab, names=frozenset())


# --------------------------------------------------------------- R1: het type


@pytest.mark.parametrize("entity_type", ["NL_BSN", "ADDRESS", "EMAIL_ADDRESS", "LOCATION"])
def test_ander_type_dan_person_blijft(entity_type: str, vocab) -> None:
    assert not _drops("Mijn man heeft koorts.", "Mijn man", vocab, entity_type)


# --------------------------------------------------------------- R4: lexicon


def test_relatiewoorden_staan_al_in_de_denylist() -> None:
    """Het lexicon wordt nooit stil breder dan de bestaande denylist-afspraak."""
    assert RELATION_TERMS <= GLINER_DENYLIST


# --------------------------------------------------------------- lijstfunctie


def test_filter_telt_wat_het_laat_vallen(vocab) -> None:
    text = "Mijn man heeft koorts en woont op Kerkstraat 8."
    man = _span(text, "Mijn man")
    adres = _span(text, "Kerkstraat 8")
    findings = [
        GlinerFinding(start=man[0], end=man[1], type="PERSON", score=0.9),
        GlinerFinding(start=adres[0], end=adres[1], type="ADDRESS", score=0.9),
    ]
    kept, dropped = filter_relation_suspicions(text, findings, vocab)
    assert dropped == 1
    assert [f.type for f in kept] == ["ADDRESS"]


# --------------------------------------------------------------- R5: schakelaar


def test_schakelaar_staat_standaard_uit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_VERIFY_RELATION_FILTER_ENABLED", raising=False)
    assert DEFAULT_VERIFY_RELATION_FILTER_ENABLED is False
    assert verify_relation_filter_enabled() is False
    for value in ("1", "true", "YES"):
        monkeypatch.setenv("PII_VERIFY_RELATION_FILTER_ENABLED", value)
        assert verify_relation_filter_enabled() is True
    monkeypatch.setenv("PII_VERIFY_RELATION_FILTER_ENABLED", "nee")
    assert verify_relation_filter_enabled() is False


# --------------------------------------------------------------- R6: endpoint


TEXT = "Mijn man heeft koorts."


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path) -> TestClient:
    monkeypatch.setenv("PII_TOKEN", "test-token-123")
    monkeypatch.setenv("PII_MASTER_KEY", base64.b64encode(b"x" * 32).decode())
    monkeypatch.setenv("VAULT_DB_PATH", str(tmp_path / "vault.db"))
    import app.main as main

    main._vault = None
    monkeypatch.setattr("app.main.gliner_importable", lambda: True)
    start, end = _span(TEXT, "Mijn man")
    monkeypatch.setattr(
        "app.main.scan_text",
        lambda text, **kwargs: [GlinerFinding(start=start, end=end, type="PERSON", score=0.9)],
    )
    return TestClient(main.app)


def _verify(client: TestClient) -> dict:
    r = client.post("/v1/verify", headers={"X-PII-Token": "test-token-123"}, json={"text": TEXT})
    assert r.status_code == 200
    return r.json()


def test_endpoint_schakelaar_uit_is_huidig_gedrag(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PII_VERIFY_RELATION_FILTER_ENABLED", raising=False)
    body = _verify(client)
    assert body["status"] == "suspect"
    assert len(body["suspicions"]) == 1
    assert body["filtered"] == 0


def test_endpoint_schakelaar_aan_filtert_en_telt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PII_VERIFY_RELATION_FILTER_ENABLED", "true")
    with caplog.at_level(logging.INFO, logger="pii-poort"):
        body = _verify(client)
    assert body["status"] == "clean"
    assert body["suspicions"] == []
    assert body["filtered"] == 1
    assert any("filtered=1" in r.getMessage() for r in caplog.records)


def test_endpoint_zonder_vocab_filtert_niet(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PII_VERIFY_RELATION_FILTER_ENABLED", "true")
    monkeypatch.setattr("app.main._verify_vocab", lambda: None)
    body = _verify(client)
    assert body["status"] == "suspect"
    assert body["filtered"] == 0
