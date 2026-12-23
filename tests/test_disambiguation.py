"""
BSN/RSIN disambiguation through the *real* AnalyzerEngine.

These are the only tests that load nl_core_news_lg, because the behaviour
under test is precisely the interaction between pattern scores, Presidio's
context boost and our layer priority — a stub would assume away the thing
being verified. Skipped when the model isn't installed.
"""

from __future__ import annotations

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402

NUMBER = "999990111"


def _chosen_type_for_number(text: str) -> str | None:
    results = get_analyzer().analyze(text=text, language="nl", entities=None)
    for candidate in select_spans(text, results, []):
        if text[candidate.start : candidate.end] == NUMBER:
            return candidate.entity_type
    return None


def test_bsn_context_wins_for_the_number() -> None:
    assert _chosen_type_for_number(f"Zijn BSN {NUMBER} staat in het dossier.") == "NL_BSN"


def test_rsin_context_wins_for_the_number() -> None:
    assert _chosen_type_for_number(f"Het RSIN {NUMBER} van de rechtspersoon.") == "NL_RSIN"


def test_bare_number_defaults_to_bsn() -> None:
    assert _chosen_type_for_number(f"Het nummer {NUMBER} staat erbij.") == "NL_BSN"


def test_regex_layer_beats_a_higher_scoring_date_time_span() -> None:
    """spaCy reads the digits as DATE_TIME at 0.85 — above BSN's 0.75. Only
    the layer priority keeps this a BSN rather than a date."""
    text = f"Zijn BSN {NUMBER} staat in het dossier."
    results = get_analyzer().analyze(text=text, language="nl", entities=None)

    assert any(
        r.entity_type == "DATE_TIME" and text[r.start : r.end] == NUMBER for r in results
    ), "precondition: spaCy still proposes DATE_TIME for the number"
    assert _chosen_type_for_number(text) == "NL_BSN"


# --- Grouped 3-3-3 BSN notation through the real analyzer -------------------

# Elfproef-valid; used in production canaries and the golden corpus.
GROUPED_VALID = "999.997.373"
GROUPED_DIGITS = "999997373"
assert GROUPED_VALID.replace(".", "") == GROUPED_DIGITS


def _final_bsn_surfaces(text: str) -> list[str]:
    results = get_analyzer().analyze(text=text, language="nl", entities=None)
    return [
        text[c.start : c.end]
        for c in select_spans(text, results, [])
        if c.entity_type == "NL_BSN"
    ]


@pytest.mark.parametrize(
    "surface",
    ["999.997.373", "999-997-373", "999 997 373"],
)
def test_grouped_bsn_final_selected_as_nl_bsn(surface: str) -> None:
    text = f"Het nummer is {surface}."
    surfaces = _final_bsn_surfaces(text)
    assert surface in surfaces, surfaces


def test_mixed_separator_grouped_bsn_not_matched() -> None:
    text = "Het nummer is 999.997-373."
    surfaces = _final_bsn_surfaces(text)
    assert "999.997-373" not in surfaces
    # Compact substrings must not salvage the mixed form either.
    assert not any(s.replace(".", "").replace("-", "") == "999997373" for s in surfaces)


def test_elfproef_invalid_grouped_not_redacted_as_bsn() -> None:
    text = "Het nummer is 123.456.789."
    assert _final_bsn_surfaces(text) == []


def test_money_shaped_grouped_not_redacted_as_bsn() -> None:
    text = "Het bedrag is 100.000.000 euro."
    assert _final_bsn_surfaces(text) == []


def test_compact_bsn_unchanged() -> None:
    text = f"Het nummer is {NUMBER}."
    assert NUMBER in _final_bsn_surfaces(text)


def test_grouped_bsn_context_boosts_above_bare() -> None:
    bare = get_analyzer().analyze(
        text=GROUPED_VALID,
        language="nl",
        entities=["NL_BSN"],
        score_threshold=0.0,
    )
    with_ctx = get_analyzer().analyze(
        text=f"bsn {GROUPED_VALID}",
        language="nl",
        entities=["NL_BSN"],
        score_threshold=0.0,
    )
    bare_score = next(r.score for r in bare if r.entity_type == "NL_BSN")
    ctx_score = next(r.score for r in with_ctx if r.entity_type == "NL_BSN")
    assert ctx_score > bare_score


def test_spaced_grouped_bsn_wins_over_or_coexists_with_date_time() -> None:
    """Spaced 3-3-3 was previously only redacted as DATE_TIME by spaCy.
    Regex layer must put NL_BSN on the digits in final selection."""
    surface = "999 997 373"
    text = f"bsn {surface}"
    results = get_analyzer().analyze(text=text, language="nl", entities=None)
    selected = select_spans(text, results, [])

    bsn_spans = [
        c
        for c in selected
        if c.entity_type == "NL_BSN" and text[c.start : c.end] == surface
    ]
    assert bsn_spans, (
        f"final selection must keep NL_BSN on spaced digits; "
        f"selected={[(c.entity_type, text[c.start:c.end]) for c in selected]}"
    )


# --- POLIS through the real analyzer ----------------------------------------

POLIS = "ZP2728882"
VALID_IBAN = "NL91ABNA0417164300"


def test_polis_bare_clears_default_score_threshold() -> None:
    results = get_analyzer().analyze(
        text=POLIS, language="nl", entities=["POLIS"], score_threshold=0.0
    )
    hits = [r for r in results if r.entity_type == "POLIS" and POLIS[r.start : r.end] == POLIS]
    assert hits, "bare ZP2728882 must be detected as POLIS"
    assert hits[0].score >= 0.4


def test_polis_context_boosts_above_bare() -> None:
    bare = get_analyzer().analyze(
        text=POLIS, language="nl", entities=["POLIS"], score_threshold=0.0
    )
    with_ctx = get_analyzer().analyze(
        text=f"polisnummer {POLIS}",
        language="nl",
        entities=["POLIS"],
        score_threshold=0.0,
    )
    bare_score = next(r.score for r in bare if r.entity_type == "POLIS")
    ctx_score = next(r.score for r in with_ctx if r.entity_type == "POLIS")
    assert ctx_score > bare_score


def test_valid_nl_iban_final_selection_has_no_polis_remnant() -> None:
    """Validated IBAN must win any overlap; trim-on-overlap must leave no
    POLIS fragment on or inside the IBAN. Empirically the POLIS pattern does
    not fire inside a continuous NL IBAN (no word boundary inside the alphanumeric
    run; bank code is 4 letters so the 2–3 letter prefix never aligns)."""
    text = (
        f"De premie wordt afgeschreven van {VALID_IBAN}, "
        "dat rekeningnummer is geen polisnummer."
    )
    results = get_analyzer().analyze(text=text, language="nl", entities=None)
    selected = select_spans(text, results, [])

    iban_spans = [
        c
        for c in selected
        if text[c.start : c.end].replace(" ", "") == VALID_IBAN
        and c.entity_type in {"NL_IBAN", "IBAN_CODE", "IBAN"}
    ]
    assert iban_spans, "final selection must keep a validated IBAN span"

    polis_on_iban = [
        c
        for c in selected
        if c.entity_type == "POLIS"
        and (
            text[c.start : c.end] == VALID_IBAN
            or VALID_IBAN in text[c.start : c.end]
            or text[c.start : c.end] in VALID_IBAN
        )
    ]
    assert polis_on_iban == [], (
        f"POLIS remnant overlapping IBAN: "
        f"{[(c.entity_type, text[c.start:c.end]) for c in polis_on_iban]}"
    )


def _final_spans(text: str) -> list[tuple[str, str]]:
    results = get_analyzer().analyze(text=text, language="nl", entities=None)
    return [
        (c.entity_type, text[c.start : c.end])
        for c in select_spans(text, results, [])
    ]


def test_bsn_label_plus_digits_final_selection_has_no_polis() -> None:
    """Separated 'BSN <digits>' must not leave a POLIS remnant on the label."""
    text = "Client heeft BSN 999990111 doorgegeven."
    spans = _final_spans(text)
    assert ("NL_BSN", "999990111") in spans
    assert not any(entity == "POLIS" for entity, _ in spans), spans


def test_kvk_label_plus_digits_final_selection_has_no_polis() -> None:
    text = "KVK 12345678"
    spans = _final_spans(text)
    assert ("NL_KVK", "12345678") in spans
    assert not any(entity == "POLIS" for entity, _ in spans), spans


def test_separated_non_label_prefix_still_polis() -> None:
    text = "ZP 2728882"
    spans = _final_spans(text)
    assert ("POLIS", "ZP 2728882") in spans


def test_contiguous_polis_unchanged() -> None:
    text = "ZP2728882"
    spans = _final_spans(text)
    assert ("POLIS", "ZP2728882") in spans


def test_contiguous_bsn_label_digits_accepted_as_polis_over_redaction() -> None:
    # Contiguous "BSN999990111" (3 letters + 9 digits) matches POLIS and has
    # no separator, so the deny-list does not apply. NL_BSN's \b\d{8,9}\b needs
    # a word boundary before the digits — none exists inside this blob — so
    # NL_BSN cannot fire. POLIS redacting the whole mashed token is accepted
    # over-redaction rather than fighting the pattern.
    text = "BSN999990111"
    spans = _final_spans(text)
    assert ("POLIS", "BSN999990111") in spans
    assert not any(entity == "NL_BSN" for entity, _ in spans), spans
