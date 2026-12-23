"""
End-to-end pseudonymize/depseudonymize via fake analyzer results — no
spaCy needed. Validates the substitution + restoration logic in
isolation.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.pseudonymizer import pseudonymize_text, restore_text
from app.vault import Vault


@dataclass
class FakeResult:
    """Stub matching the surface of presidio_analyzer.RecognizerResult
    that ``pseudonymize_text`` reads."""

    start: int
    end: int
    entity_type: str
    score: float = 0.9
    analysis_explanation = None
    recognition_metadata: dict | None = None


def test_pseudonymize_replaces_spans_right_to_left(temp_vault: Vault) -> None:
    text = "Ik ben Jan Jansen en mijn BSN is 111222333."
    results = [
        FakeResult(start=7, end=17, entity_type="PERSON"),
        FakeResult(start=33, end=42, entity_type="NL_BSN"),
    ]

    redacted, spans = pseudonymize_text(text, "user_1", results, temp_vault)

    assert "Jan Jansen" not in redacted
    assert "111222333" not in redacted
    assert "<PERSON_" in redacted
    assert "<NL_BSN_" in redacted
    assert len(spans) == 2


def test_pseudonymize_then_depseudonymize_roundtrips(temp_vault: Vault) -> None:
    text = "Beste Jan Jansen, je BSN 111222333 en e-mail jan@example.nl."
    results = [
        FakeResult(start=6, end=16, entity_type="PERSON"),
        FakeResult(start=25, end=34, entity_type="NL_BSN"),
        FakeResult(start=45, end=60, entity_type="EMAIL_ADDRESS"),
    ]

    redacted, _ = pseudonymize_text(text, "user_1", results, temp_vault)
    restored = restore_text(redacted, "user_1", temp_vault)

    assert restored == text


def test_repeated_value_yields_same_token(temp_vault: Vault) -> None:
    text = "Jan Jansen sprak met Jan Jansen."
    results = [
        FakeResult(start=0, end=10, entity_type="PERSON"),
        FakeResult(start=21, end=31, entity_type="PERSON"),
    ]

    redacted, spans = pseudonymize_text(text, "user_1", results, temp_vault)

    assert spans[0].token == spans[1].token, (
        "Same name in same vault should be pseudonymized to the same token"
    )
    # And only one token instance appears twice in the redacted text.
    assert redacted.count(f"<{spans[0].token}>") == 2


def test_unknown_tokens_in_restore_are_left_alone(temp_vault: Vault) -> None:
    # No store call → lookup returns None → token stays in place.
    text = "Hi <PERSON_abcdef>, hoe gaat het?"
    restored = restore_text(text, "user_1", temp_vault)
    assert restored == text


def test_overlapping_spans_keep_higher_score(temp_vault: Vault) -> None:
    # Presidio sometimes returns nested matches (PERSON inside ORGANIZATION).
    # The higher-confidence outer span wins; the fully-covered inner span
    # has no free remainder after trim, so it is still dropped — same as
    # the old discard behaviour for nested containment.
    text = "Ahold Delhaize bezoekt Marieke"
    results = [
        FakeResult(start=0, end=14, entity_type="ORGANIZATION", score=0.85),
        FakeResult(start=0, end=5, entity_type="PERSON", score=0.7),
    ]

    redacted, spans = pseudonymize_text(text, "user_1", results, temp_vault)

    assert len(spans) == 1
    assert spans[0].type == "ORGANIZATION"
    assert "<ORGANIZATION_" in redacted
