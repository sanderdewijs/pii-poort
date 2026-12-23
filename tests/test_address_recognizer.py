"""
Pattern-only tests for the Dutch street address recognizer. No spaCy —
``PatternRecognizer.analyze`` runs the regex on its own.

The last test in this file is the precision gate: it sweeps the whole
golden corpus and asserts the pattern claims the address markers and
nothing else. Any future widening of the suffix list has to survive it.
"""

import pytest

from app.recognizers.nl_address import (
    DutchStreetAddressRecognizer,
    is_deny_listed_street,
)


def _address_hits(text: str) -> list:
    return DutchStreetAddressRecognizer().analyze(text=text, entities=["ADDRESS"])


def _best_span(text: str) -> str | None:
    """The span the pipeline would keep: highest score, then longest."""
    hits = _address_hits(text)
    if not hits:
        return None
    best = max(hits, key=lambda r: (r.score, r.end - r.start))
    return text[best.start : best.end]


# --- Postcode-anchored: street + number + postcode + city as one span --------


@pytest.mark.parametrize(
    "street",
    [
        "Meridiaanhof",
        "Wilgenstede",
        "Kortenaerkade",
        "Zilvermeeuwstraat",
        "Beukenhorst",
        "Ravelijnsingel",
        "Turfschipperslaan",
        "Hondsdrafweg",
        "Amperestraat",
        "Klaproosdreef",
    ],
)
def test_every_canary_street_is_covered_whole(street: str) -> None:
    """The ten shadowlab canary streets, in the sentence template that
    produced 135 partial leaks."""
    address = f"{street} 186, 5803 CS Alkmaar"
    text = f"Huisbezoek gepland bij Ruben Sterrenburg, {address}."
    assert _best_span(text) == address


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "Kerkstraat 8, 3811 ER Amersfoort.",
            "Kerkstraat 8, 3811 ER Amersfoort",
        ),
        ("Postbus 245, 7400 AE Deventer", "Postbus 245, 7400 AE Deventer"),
        (
            "Van Alkemadelaan 12a, 2597 AA Den Haag",
            "Van Alkemadelaan 12a, 2597 AA Den Haag",
        ),
        (
            "Prof. Dr. Dorgelolaan 20, 5612 AZ Eindhoven",
            "Prof. Dr. Dorgelolaan 20, 5612 AZ Eindhoven",
        ),
        (
            "Wilgenstede 88, 9999 ZZ Alphen aan den Rijn",
            "Wilgenstede 88, 9999 ZZ Alphen aan den Rijn",
        ),
        (
            "Kortenaerkade 5, 2518 AR 's-Gravenhage",
            "Kortenaerkade 5, 2518 AR 's-Gravenhage",
        ),
        (
            'client_addr="Wilgenstede 99, 1739 WN Venlo" dur=12ms',
            "Wilgenstede 99, 1739 WN Venlo",
        ),
    ],
)
def test_full_address_forms(text: str, expected: str) -> None:
    assert _best_span(text) == expected


def test_multiword_street_needs_a_title_or_a_particle() -> None:
    """``Burgemeester de Withstraat`` must come along whole, but an open
    capitalised slot before the street would eat the verb in
    ``Woont Turfschipperslaan 3`` — measured during calibration."""
    assert (
        _best_span("Burgemeester de Withstraat 120-bis")
        == "Burgemeester de Withstraat 120-bis"
    )
    assert _best_span("Woont Turfschipperslaan 3") == "Turfschipperslaan 3"


def test_span_does_not_swallow_trailing_punctuation() -> None:
    """A winning span is never edge-stripped the way a trimmed remainder
    is, so the pattern itself must stop before the period."""
    span = _best_span("Meridiaanhof 151, 7562 YG Deventer.")
    assert span is not None
    assert not span.endswith((".", ","))


def test_city_never_reaches_across_a_line_break() -> None:
    """Only spaces and tabs are allowed before the city; a newline would
    let the span claim the first word of the next line."""
    text = "Adres:\nBeukenhorst 73, 2425 RN Amersfoort\nBetreft: verwijzing"
    assert _best_span(text) == "Beukenhorst 73, 2425 RN Amersfoort"


# --- No postcode: the suffix list carries the weight -------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Ik woon op de Dorpsstraat 12 in Zwolle,", "Dorpsstraat 12"),
        ("bezoek Hondsdrafweg 7", "Hondsdrafweg 7"),
        ("Beukenhorst 73a", "Beukenhorst 73a"),
    ],
)
def test_street_and_number_without_postcode(text: str, expected: str) -> None:
    assert _best_span(text) == expected


def test_house_number_addition_stops_before_a_following_word() -> None:
    """The single-letter addition carries a negative lookahead so that
    ``12 in Zwolle`` does not become ``12 i``."""
    assert _best_span("Dorpsstraat 12 in Zwolle") == "Dorpsstraat 12"


# --- Precision --------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Nederland 1 zond het uit",  # measured false positive
        "Zeeland 4",
        "Gelderland 2",
        "zie bijlage 3 voor de uitslag",
        "conform artikel 12 lid 2",
        "Berg 12",  # bare suffix word: too short
        "Weg 5",
        "Hof 3",
        "Markt 12",
        "Ferritine 12 nmol",
        "1000 mg per dag",
        "vitamine D 28",
        "Vergadering 3 is verzet",  # why -ring is not a suffix
        "Verzekering 2 loopt af",
        "de kerkstraat is afgesloten",  # lowercase: case-sensitive on purpose
    ],
)
def test_not_an_address(text: str) -> None:
    assert _address_hits(text) == []


@pytest.mark.parametrize("word", ["Nederland", "Zeeland", "Buitenland"])
def test_deny_listed_streets_are_rejected_outright(word: str) -> None:
    assert is_deny_listed_street(f"{word} 1") is True
    assert DutchStreetAddressRecognizer().validate_result(f"{word} 1") is False


@pytest.mark.parametrize("text", ["Beukenhorst 73", "Kerkstraat 8, 3811 ER"])
def test_real_addresses_are_left_to_score_and_context(text: str) -> None:
    """Reject-only guard: never ``True``, or the score is pinned to MAX."""
    assert is_deny_listed_street(text) is False
    assert DutchStreetAddressRecognizer().validate_result(text) is None


def test_postcode_suffix_guard_is_shared_with_the_postcode_recognizer() -> None:
    """One source of truth for the dosage/stopword suffixes — a match
    whose postcode part is really ``1000 mg`` is rejected here too."""
    assert DutchStreetAddressRecognizer().validate_result("Beukenhorst 7, 1000 mg") is False


def test_postcode_anchored_pattern_outscores_a_boosted_postcode() -> None:
    """Score is weighed before length in span selection, and a
    context-boosted NL_POSTCODE reaches 0.85. Below that the postcode
    wins the overlap and the address is cut into pieces again."""
    hits = _address_hits("Kerkstraat 8, 3811 ER Amersfoort")
    anchored = max(hits, key=lambda r: r.score)
    assert anchored.score > 0.85
    assert anchored.score == pytest.approx(0.9)


def test_no_false_positives_over_the_golden_corpus() -> None:
    """Precision gate. The pattern must claim exactly the corpus address
    markers and nothing else across all 48 records."""
    from tests.corpus.corpus_eval import CORPUS_PATH, load_corpus

    found = {
        (record.id, record.stripped_text[hit.start : hit.end])
        for record in load_corpus(CORPUS_PATH)
        for hit in _address_hits(record.stripped_text)
    }
    assert found == {
        ("gc-005", "Dorpsstraat 12"),
        ("gc-015", "Kerkstraat 8, 3811 ER Amersfoort"),
        ("gc-032", "Postbus 245, 7400 AE Deventer"),
        ("gc-051", "Wilgenstede 99, 1739 WN Venlo"),
    }
