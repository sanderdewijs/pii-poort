"""
Manifest layer: alias matching, and the layer-priority rule that a
probabilistic NER span may never override a declared manifest hit.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.manifest import build_entries, find_matches
from app.pseudonymizer import select_spans
from app.vault import Vault


@dataclass
class FakeResult:
    """Stub matching the surface of presidio_analyzer.RecognizerResult
    that the pseudonymizer reads."""

    start: int
    end: int
    entity_type: str
    score: float = 0.9
    analysis_explanation = None
    recognition_metadata: dict | None = None


def _ner(start: int, end: int, entity_type: str, score: float = 0.85) -> FakeResult:
    return FakeResult(
        start=start,
        end=end,
        entity_type=entity_type,
        score=score,
        recognition_metadata={"recognizer_name": "SpacyRecognizer"},
    )


def _regex(start: int, end: int, entity_type: str, score: float = 1.0) -> FakeResult:
    return FakeResult(
        start=start,
        end=end,
        entity_type=entity_type,
        score=score,
        recognition_metadata={"recognizer_name": "DutchBSNRecognizer"},
    )


def test_aliases_match_case_insensitively() -> None:
    entries = build_entries([{"type": "PERSON", "values": ["De Boer"]}])
    text = "Volgens BOER en de boer en De Boer is dat onjuist."

    matches = find_matches(text, entries)

    # "BOER" alone is not the alias "De Boer" — two alias hits, not three.
    assert len(matches) == 2
    assert all(m.entity_type == "PERSON" for m in matches)


def test_alias_does_not_match_inside_longer_word() -> None:
    entries = build_entries([{"type": "PERSON", "values": ["Boer"]}])
    text = "De boerderij van Boer is bekend."

    matches = find_matches(text, entries)

    assert len(matches) == 1
    assert text[matches[0].start : matches[0].end] == "Boer"


def test_alias_matches_across_a_line_wrap() -> None:
    entries = build_entries([{"type": "PERSON", "values": ["J. de Boer"]}])
    text = "Namens J. de\nBoer wordt bezwaar gemaakt."

    matches = find_matches(text, entries)

    assert len(matches) == 1


def test_too_short_aliases_are_dropped() -> None:
    # A bare initial would match half the document.
    entries = build_entries([{"type": "PERSON", "values": ["S", "", "De Boer"]}])

    assert entries[0].aliases == ("De Boer",)


def test_manifest_hit_survives_an_overlapping_ner_span() -> None:
    """The BOER regression: spaCy proposes a longer, lower-confidence span
    that swallows the known party. The manifest must still win.

    Trim rationale: the NER span is no longer discarded wholesale — its
    non-overlapping prefix ("Woonwinkel") is kept as a remainder. The
    manifest hit itself must remain intact at the original offsets.
    """
    text = "Verweerder Woonwinkel De Boer betwist de vordering."
    entries = build_entries([{"type": "PERSON", "values": ["De Boer"]}])
    manifest_matches = find_matches(text, entries)
    # spaCy reads "Woonwinkel De Boer" as one organisation, overlapping the party.
    ner = [_ner(11, 29, "ORGANIZATION", score=0.85)]

    selected = select_spans(text, ner, manifest_matches)

    man = next(c for c in selected if c.layer == "manifest")
    assert text[man.start : man.end] == "De Boer"
    assert man.start == text.index("De Boer")
    # Remainder of the NER span after the manifest carve-out.
    assert any(
        c.layer == "ner" and text[c.start : c.end] == "Woonwinkel" for c in selected
    )


def test_regex_layer_beats_a_higher_scoring_ner_span() -> None:
    text = "BSN 999990111 hoort bij het dossier."
    ner = [_ner(4, 13, "PERSON", score=0.99)]
    regex = [_regex(4, 13, "NL_BSN", score=0.6)]

    selected = select_spans(text, [*ner, *regex], [])

    assert [c.layer for c in selected] == ["regex"]
    assert selected[0].entity_type == "NL_BSN"


def test_longest_alias_wins_within_the_manifest_layer() -> None:
    text = "Namens J. de Boer is bezwaar gemaakt."
    entries = build_entries([{"type": "PERSON", "values": ["J. de Boer", "de Boer"]}])

    selected = select_spans(text, [], find_matches(text, entries))

    assert len(selected) == 1
    assert text[selected[0].start : selected[0].end] == "J. de Boer"


def test_ner_still_fills_gaps_the_manifest_leaves_open() -> None:
    text = "De Boer sprak met Jan Jansen."
    entries = build_entries([{"type": "PERSON", "values": ["De Boer"]}])
    ner = [_ner(18, 28, "PERSON")]

    selected = select_spans(text, ner, find_matches(text, entries))

    assert [c.layer for c in selected] == ["manifest", "ner"]


def test_aliases_of_one_entity_share_a_token(temp_vault: Vault) -> None:
    from app.pseudonymizer import pseudonymize_text

    text = "J. de Boer, hierna De Boer, stelt dat BOER gelijk heeft."
    entries = build_entries(
        [{"type": "PERSON", "values": ["J. de Boer", "De Boer", "BOER"]}]
    )

    redacted, spans = pseudonymize_text(
        text, "case_1", [], temp_vault, find_matches(text, entries)
    )

    assert len({s.token for s in spans}) == 1, (
        "Aliases of one party must pseudonymize to a single token"
    )
    assert "Boer" not in redacted
    assert "BOER" not in redacted


def test_manifest_entities_restore_to_their_canonical_form(temp_vault: Vault) -> None:
    from app.pseudonymizer import pseudonymize_text, restore_text

    text = "BOER stelt dat."
    entries = build_entries(
        [{"type": "PERSON", "values": ["BOER"], "canonical": "J. de Boer"}]
    )

    redacted, _ = pseudonymize_text(
        text, "case_1", [], temp_vault, find_matches(text, entries)
    )
    restored = restore_text(redacted, "case_1", temp_vault)

    assert restored == "J. de Boer stelt dat."
