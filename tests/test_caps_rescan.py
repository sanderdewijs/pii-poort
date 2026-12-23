"""Tests voor de hoofdletter-herscan.

De eerste helft draait zonder spaCy (reeksdetectie, kapitalisatie, denylist).
De tweede helft laadt het model en bewaakt de eigenlijke regressie: een
achternaam in kapitalen moet geredigeerd worden, medische afkortingen niet.
Aanleiding: een shadowlab-run waarin een achternaam achter "DE HEER"
ongeredigeerd door de productie-redactor kwam. Alle namen hieronder zijn
verzonnen; ze hebben de vorm van dat lek, niet de naam eruit.
"""

from __future__ import annotations

import pytest

from app.caps_rescan import (
    caps_rescan_enabled,
    filter_caps_denylist,
    find_caps_runs,
    normalize_caps,
)


class StubResult:
    """Minimale RecognizerResult-vervanger voor de denylist-filter."""

    def __init__(self, start: int, end: int) -> None:
        self.start = start
        self.end = end


def test_finds_run_of_two_or_more_caps_words() -> None:
    text = "ATTENTIE VAN: DE HEER VAN BERKHOUT is langs geweest"

    runs = find_caps_runs(text)

    assert len(runs) == 1
    start, end = runs[0]
    assert text[start:end] == "ATTENTIE VAN: DE HEER VAN BERKHOUT"


def test_single_caps_word_is_not_a_run() -> None:
    """Losse medische afkortingen zijn in dit corpus de norm, geen naam."""
    assert find_caps_runs("Ik heb COPD en gebruik daarvoor medicatie") == []


def test_adjacent_acronyms_do_form_a_run_but_survive_on_content() -> None:
    """Twee afkortingen náást elkaar vormen wel een reeks; dat de herscan
    daar niets van maakt is aan spaCy, niet aan de reeksdetectie."""
    assert find_caps_runs("MRI EN CT zijn aangevraagd") != []


def test_normalize_preserves_length_so_offsets_stay_valid() -> None:
    text = "T.A.V. MEVROUW JANSEN, zie bijlage"
    runs = find_caps_runs(text)

    normalized = normalize_caps(text, runs)

    assert normalized is not None
    assert len(normalized) == len(text)
    assert "Mevrouw Jansen" in normalized
    assert normalized[len(text) - 7 :] == text[len(text) - 7 :]


def test_normalize_leaves_text_outside_runs_untouched() -> None:
    text = "Beste mevrouw, DE HEER VAN BERKHOUT belde vandaag."
    runs = find_caps_runs(text)

    normalized = normalize_caps(text, runs)

    assert normalized is not None
    assert normalized.startswith("Beste mevrouw, ")
    assert normalized.endswith(" belde vandaag.")


def test_denylist_drops_fixed_letter_phrases() -> None:
    text = "MET VRIENDELIJKE GROET"
    results = [StubResult(4, len(text))]

    assert filter_caps_denylist(results, text) == []


def test_denylist_keeps_a_name_behind_a_role_word() -> None:
    text = "DE HEER VAN BERKHOUT"
    results = [StubResult(0, len(text))]

    assert len(filter_caps_denylist(results, text)) == 1


def test_rescan_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_CAPS_RESCAN_ENABLED", "false")
    assert caps_rescan_enabled() is False


def test_rescan_defaults_to_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_CAPS_RESCAN_ENABLED", raising=False)
    assert caps_rescan_enabled() is True


spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def redacted_types(analyzer, text: str) -> dict[str, str]:
    """Map van geredigeerde tekst → entiteitstype, via het echte servicepad."""
    results = analyze_text(analyzer, text, None)
    return {text[c.start : c.end]: c.entity_type for c in select_spans(text, results, [])}


@pytest.mark.parametrize(
    "surname",
    ["BERKHOUT", "WALSTRA", "KOOIJMAN", "VERMEULEN", "DOORNBOS"],
)
def test_bare_caps_surname_is_redacted(analyzer, surname: str) -> None:
    """Zonder herscan was dit 0/10 — spaCy ziet in kapitalen geen naam."""
    text = f"MET VRIENDELIJKE GROET, PIETER {surname}"

    covered = any(
        surname in span and entity == "PERSON"
        for span, entity in redacted_types(analyzer, text).items()
    )

    assert covered, f"{surname} bleef ongeredigeerd"


def test_caps_surname_behind_role_word_is_redacted(analyzer) -> None:
    """Directe regressie op het gemeten productielek."""
    text = "ATTENTIE VAN: DE HEER VAN BERKHOUT (zie bijlage)"

    covered = any(
        "BERKHOUT" in span and entity == "PERSON"
        for span, entity in redacted_types(analyzer, text).items()
    )

    assert covered


def test_medical_acronyms_stay_clean(analyzer) -> None:
    """Over-redactie is een echte kost (LLM-begrip, vault-hygiëne)."""
    text = "Ik heb COPD en ME, en er is een MRI EN CT SCAN aangevraagd."

    redacted = redacted_types(analyzer, text)

    for acronym in ("COPD", "ME", "MRI", "CT"):
        assert not any(acronym == span.strip() for span in redacted), (
            f"{acronym} werd onterecht geredigeerd: {redacted}"
        )


def test_disabling_rescan_restores_the_blind_spot(
    analyzer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bewijst dat de herscan de oorzaak van de winst is, niet iets anders."""
    monkeypatch.setenv("PII_CAPS_RESCAN_ENABLED", "false")
    text = "MET VRIENDELIJKE GROET, PIETER BERKHOUT"

    covered = any("BERKHOUT" in span for span in redacted_types(analyzer, text))

    assert not covered
