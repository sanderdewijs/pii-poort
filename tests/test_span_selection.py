"""
Span-overlap resolution: trim remainders instead of discarding losers.

Synthetic candidates only (no spaCy/GLiNER). Covers the Kerkstraat leak
and the general remainder rules.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.manifest import build_entries, find_matches
from app.pseudonymizer import (
    Candidate,
    _select_non_overlapping,
    pseudonymize_text,
    restore_text,
    select_spans,
)
from app.vault import Vault


@dataclass
class FakeResult:
    """Stub matching the surface of presidio_analyzer.RecognizerResult."""

    start: int
    end: int
    entity_type: str
    score: float = 0.9
    analysis_explanation = None
    recognition_metadata: dict | None = None


def _ner(
    start: int, end: int, entity_type: str, score: float = 0.99
) -> FakeResult:
    return FakeResult(
        start=start,
        end=end,
        entity_type=entity_type,
        score=score,
        recognition_metadata={"recognizer_name": "DutchGLiNERRecognizer"},
    )


def _regex(
    start: int,
    end: int,
    entity_type: str,
    score: float = 0.5,
    recognizer: str = "DutchPostcodeRecognizer",
) -> FakeResult:
    return FakeResult(
        start=start,
        end=end,
        entity_type=entity_type,
        score=score,
        recognition_metadata={"recognizer_name": recognizer},
    )


def test_address_recognizer_outranks_postcode_into_one_span() -> None:
    """Production path since the ADDRESS recognizer landed: both spans are
    regex, so score decides, and 0.9 beats a context-boosted postcode.

    This is the counterpart of the GLiNER scenario below. There the
    address arrives from a statistical layer, loses, and survives as two
    trimmed remainders; here it arrives from a pattern, wins, and
    absorbs the postcode into a single span and a single vault token.
    """
    text = (
        "Betreft: verwijzing dhr. P. Bakker, geb. 03-07-1958, "
        "Kerkstraat 8, 3811 ER Amersfoort."
    )
    selected = select_spans(
        text,
        [
            _regex(53, 85, "ADDRESS", score=0.90, recognizer="DutchStreetAddressRecognizer"),
            _regex(67, 74, "NL_POSTCODE", score=0.85),
        ],
        [],
    )

    assert len(selected) == 1
    only = selected[0]
    assert only.entity_type == "ADDRESS"
    assert text[only.start : only.end] == "Kerkstraat 8, 3811 ER Amersfoort"
    assert only.layer == "regex"


def test_kerkstraat_address_trimmed_around_postcode() -> None:
    """Regex postcode wins the overlap; ADDRESS remainders stay redacted.

    GLiNER path — the optional statistical layer still proposes a broad
    ADDRESS span on layer ``ner``, which loses to any regex. Since the
    ADDRESS recognizer landed this is no longer how production sees an
    address (see the test above), but the trim rule it pins down still
    guards every other ner-vs-regex collision.

    Real leak case (GLiNER): ADDRESS 53-85 swallowed by NL_POSTCODE 67-74
    used to drop the whole address, leaving 'Kerkstraat 8, ' in the clear.
    """
    text = (
        "Betreft: verwijzing dhr. P. Bakker, geb. 03-07-1958, "
        "Kerkstraat 8, 3811 ER Amersfoort."
    )
    assert text[53:85] == "Kerkstraat 8, 3811 ER Amersfoort"
    assert text[67:74] == "3811 ER"

    selected = select_spans(
        text,
        [
            _ner(53, 85, "ADDRESS", score=0.99),
            _regex(67, 74, "NL_POSTCODE", score=0.50),
        ],
        [],
    )

    by_type = {(c.entity_type, text[c.start : c.end]): c for c in selected}
    assert ("NL_POSTCODE", "3811 ER") in by_type
    assert ("ADDRESS", "Kerkstraat 8") in by_type
    assert ("ADDRESS", "Amersfoort") in by_type

    kerk = by_type[("ADDRESS", "Kerkstraat 8")]
    assert kerk.start == 53 and kerk.end == 65
    assert kerk.layer == "ner"
    assert kerk.vault_value == "Kerkstraat 8"

    city = by_type[("ADDRESS", "Amersfoort")]
    assert city.start == 75 and city.end == 85
    assert city.vault_value == "Amersfoort"


def test_remainder_shorter_than_three_chars_is_dropped() -> None:
    text = "xx12345yy"  # positions 0..9
    # Keep middle 2-7 "12345"; left "xx" (2) and right "yy" (2) both < 3.
    candidates = [
        Candidate(
            start=2,
            end=7,
            entity_type="NL_BSN",
            score=0.9,
            layer="regex",
            recognizer="DutchBSNRecognizer",
            vault_value="12345",
        ),
        Candidate(
            start=0,
            end=9,
            entity_type="PERSON",
            score=0.5,
            layer="ner",
            recognizer="SpacyRecognizer",
            vault_value=text[0:9],
        ),
    ]

    selected = _select_non_overlapping(candidates, text)

    assert len(selected) == 1
    assert selected[0].entity_type == "NL_BSN"
    assert text[selected[0].start : selected[0].end] == "12345"


def test_candidate_overlapping_two_kept_spans_yields_middle_remainder() -> None:
    """One wide span minus two kept islands → left, middle, and right."""
    text = "AAA----BBB----CCC"  # 0-3 AAA, 7-10 BBB, 14-17 CCC; full 0-17
    # After strip of '-', free ranges: AAA, BBB, CCC — all length 3.
    kept_first = [
        Candidate(
            start=0,
            end=3,
            entity_type="X",
            score=1.0,
            layer="regex",
            recognizer="r",
            vault_value="AAA",
        ),
        Candidate(
            start=14,
            end=17,
            entity_type="Y",
            score=1.0,
            layer="regex",
            recognizer="r",
            vault_value="CCC",
        ),
        Candidate(
            start=0,
            end=17,
            entity_type="Z",
            score=0.5,
            layer="ner",
            recognizer="n",
            vault_value=text,
        ),
    ]

    selected = _select_non_overlapping(kept_first, text)
    pieces = [(c.entity_type, text[c.start : c.end]) for c in selected]

    assert ("X", "AAA") in pieces
    assert ("Y", "CCC") in pieces
    assert ("Z", "BBB") in pieces
    assert len(selected) == 3


def test_manifest_intact_when_ner_overlaps_loser_is_trimmed() -> None:
    """Manifest is never trimmed by lower layers; NER yields a remainder.

    Trim rationale: previously the whole NER span was discarded, which hid
    the non-overlapping prefix ('Woonwinkel') even though only 'De Boer'
    collided with the manifest.
    """
    text = "Verweerder Woonwinkel De Boer betwist de vordering."
    entries = build_entries([{"type": "PERSON", "values": ["De Boer"]}])
    manifest_matches = find_matches(text, entries)
    ner = [_ner(11, 29, "ORGANIZATION", score=0.85)]  # "Woonwinkel De Boer"

    selected = select_spans(text, ner, manifest_matches)

    layers = [c.layer for c in selected]
    assert "manifest" in layers
    assert any(
        c.layer == "manifest" and text[c.start : c.end] == "De Boer"
        for c in selected
    )
    # Remainder after stripping the space before "De Boer".
    assert any(
        c.layer == "ner" and text[c.start : c.end] == "Woonwinkel" for c in selected
    )
    # Manifest offsets untouched.
    man = next(c for c in selected if c.layer == "manifest")
    assert man.start == text.index("De Boer")
    assert man.end == man.start + len("De Boer")


def test_same_layer_loser_yields_remainder_not_discard() -> None:
    """Within one layer the winner stays; the loser keeps its free tail."""
    text = "ABCDEFGHIJ"  # 0-10
    candidates = [
        Candidate(
            start=0,
            end=6,
            entity_type="ORG",
            score=0.9,
            layer="ner",
            recognizer="SpacyRecognizer",
            vault_value="ABCDEF",
        ),
        Candidate(
            start=4,
            end=10,
            entity_type="PERSON",
            score=0.7,
            layer="ner",
            recognizer="SpacyRecognizer",
            vault_value="EFGHIJ",
        ),
    ]

    selected = _select_non_overlapping(candidates, text)
    pieces = {text[c.start : c.end] for c in selected}

    assert "ABCDEF" in pieces
    assert "GHIJ" in pieces
    assert "EFGHIJ" not in pieces


def test_pseudonymize_trimmed_address_roundtrips(temp_vault: Vault) -> None:
    """E2E: postcode + trimmed address tokens; restore rebuilds remainder text."""
    text = (
        "Betreft: verwijzing dhr. P. Bakker, geb. 03-07-1958, "
        "Kerkstraat 8, 3811 ER Amersfoort."
    )
    results = [
        _ner(53, 85, "ADDRESS", score=0.99),
        _regex(67, 74, "NL_POSTCODE", score=0.50),
    ]

    redacted, spans = pseudonymize_text(text, "case_trim", results, temp_vault)

    assert "3811 ER" not in redacted
    assert "Kerkstraat 8" not in redacted
    assert "Amersfoort" not in redacted
    assert any(s.type == "NL_POSTCODE" for s in spans)
    address_spans = [s for s in spans if s.type == "ADDRESS"]
    assert len(address_spans) == 2
    # vault_value for remainders is what was replaced (via token lookup).
    restored = restore_text(redacted, "case_trim", temp_vault)
    assert restored == text
    for span in address_spans:
        original = temp_vault.lookup("case_trim", span.token)
        assert original in {"Kerkstraat 8", "Amersfoort"}
