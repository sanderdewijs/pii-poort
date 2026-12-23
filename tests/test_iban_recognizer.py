"""IBAN-herkenning: één recognizer, één type, geen toevalswinnaar.

Tot 2026-08-07 draaiden ``DutchIBANRecognizer`` (NL_IBAN) en Presidio's
``IbanRecognizer`` (IBAN_CODE) naast elkaar. Op een Nederlands IBAN vuurden ze
allebei met score 1.00 op exact dezelfde span, waardoor de overlap-resolutie
per proces een andere winnaar koos — dezelfde rekening kreeg wisselend een
NL_IBAN- of IBAN_CODE-token in de vault. Deze tests bewaken de fix.
"""

from __future__ import annotations

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import get_analyzer  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def iban_hits(analyzer, text: str) -> list:
    return [r for r in analyzer.analyze(text=text, language="nl") if "IBAN" in r.entity_type]


def test_only_one_iban_recognizer_is_registered(analyzer) -> None:
    """De oorzaak van het niet-deterministische type, niet alleen het symptoom."""
    names = [r.name for r in analyzer.registry.recognizers]

    assert "IbanRecognizer" not in names
    assert names.count("DutchIBANRecognizer") == 1


def test_dutch_iban_yields_exactly_one_candidate(analyzer) -> None:
    hits = iban_hits(analyzer, "Het bedrag gaat van NL91ABNA0417164300 af.")

    assert len(hits) == 1
    assert hits[0].entity_type == "NL_IBAN"


@pytest.mark.parametrize(
    ("label", "text"),
    [
        ("spaties", "Rekening NL91 ABNA 0417 1643 00 graag."),
        ("streepjes", "Rekening NL91-ABNA-0417-1643-00 graag."),
        ("kleine letters", "rekening nl91abna0417164300 graag."),
    ],
)
def test_dutch_iban_notation_variants(analyzer, label: str, text: str) -> None:
    """Notatievarianten zijn de norm, geen randgeval (learning 2.4)."""
    assert iban_hits(analyzer, text), f"variant '{label}' werd gemist"


@pytest.mark.parametrize(
    ("land", "text"),
    [
        ("BE", "Rekening BE68539007547034 graag."),
        ("DE", "Rekening DE89370400440532013000 graag."),
        ("FR", "Rekening FR1420041010050500013M02606 graag."),
    ],
)
def test_foreign_ibans_are_covered(analyzer, land: str, text: str) -> None:
    """Het NL-only patroon liet deze volledig lopen; de brede check niet."""
    hits = iban_hits(analyzer, text)

    assert hits, f"{land}-IBAN werd gemist"
    assert hits[0].entity_type == "NL_IBAN"


@pytest.mark.parametrize(
    ("label", "text"),
    [
        ("ongeldige checksum", "Rekening NL91ABNA0417164301 graag."),
        ("polisnummer met landcode", "Mijn polisnummer is CZ12345678."),
        ("polis met spatie", "Polis VGZ 1234567890 loopt tot eind dit jaar."),
        ("bsn", "Mijn burgerservicenummer is 999990111."),
        ("postcode", "Ik woon op 1012 EN in Amsterdam."),
        ("dossiernummer", "Dossier AB12CD3456789012 staat open."),
        ("medicatie", "Ik slik B12 en ijzertabletten."),
    ],
)
def test_lookalikes_stay_clean(analyzer, label: str, text: str) -> None:
    """De brede check is niet losser: landformaat + check digits filteren."""
    hits = iban_hits(analyzer, text)

    assert not hits, f"'{label}' werd onterecht als IBAN gezien: {hits}"
