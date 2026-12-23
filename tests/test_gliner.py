"""
Unit + optional integration tests for the GLiNER NER layer.

Fast tests never load the model. Integration tests require
``PII_GLINER_TESTS=1`` and a working ``gliner`` install + HF cache.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from app.analyzer import gliner_enabled
from app.recognizers.nl_gliner import (
    GLINER_DENYLIST,
    GLINER_ENTITY_MAPPING,
    filter_denylist_results,
    gliner_threshold,
)

_GLINER_TESTS = os.environ.get("PII_GLINER_TESTS", "").strip().lower() in {
    "1",
    "true",
    "yes",
}


def _fake_result(start: int, end: int, entity_type: str = "PERSON", score: float = 0.9):
    """Minimal stand-in for RecognizerResult (only fields the filter uses)."""
    return SimpleNamespace(
        start=start,
        end=end,
        entity_type=entity_type,
        score=score,
    )


# ---------------------------------------------------------------------------
# Fast unit tests — no model load
# ---------------------------------------------------------------------------


def test_entity_mapping_has_expected_labels_and_no_location() -> None:
    assert GLINER_ENTITY_MAPPING == {
        "person": "PERSON",
        "address": "ADDRESS",
        "postal code": "NL_POSTCODE",
        "phone number": "NL_PHONE",
        "email": "EMAIL_ADDRESS",
        "date of birth": "DATE_TIME",
        "social security number": "NL_BSN",
    }
    assert "location" not in GLINER_ENTITY_MAPPING
    assert "LOCATION" not in GLINER_ENTITY_MAPPING.values()


def test_denylist_contains_pronouns_and_roles() -> None:
    for term in ("ik", "huisarts", "cliënt", "patient", "als kind"):
        assert term in GLINER_DENYLIST
    # Hospital names are handled by omitting the GLiNER "location" label, not denylist.
    assert "umcg" not in GLINER_DENYLIST


def test_filter_drops_denylist_case_insensitive() -> None:
    text = "Ik gebruik prednison. HUISARTS belt terug."
    ik = text.index("Ik")
    huisarts = text.index("HUISARTS")
    results = [
        _fake_result(ik, ik + len("Ik")),
        _fake_result(huisarts, huisarts + len("HUISARTS")),
    ]
    kept = filter_denylist_results(results, text)  # type: ignore[arg-type]
    assert kept == []


def test_filter_drops_short_spans() -> None:
    text = "X is hier en Jan Jansen ook."
    results = [
        _fake_result(0, 1),  # X
        _fake_result(16, 26),  # Jan Jansen
    ]
    kept = filter_denylist_results(results, text)  # type: ignore[arg-type]
    assert len(kept) == 1
    assert (kept[0].start, kept[0].end) == (16, 26)


def test_filter_keeps_real_names() -> None:
    text = "huisarts De Groot schrijft voor."
    # "huisarts" and "De Groot" as separate spans
    results = [
        _fake_result(0, 8),  # huisarts
        _fake_result(9, 17),  # De Groot
    ]
    kept = filter_denylist_results(results, text)  # type: ignore[arg-type]
    assert len(kept) == 1
    assert text[kept[0].start : kept[0].end] == "De Groot"


def test_filter_strips_before_length_and_denylist_check() -> None:
    text = "  ik  "
    results = [_fake_result(0, 6)]
    kept = filter_denylist_results(results, text)  # type: ignore[arg-type]
    assert kept == []


def test_gliner_enabled_default_false(monkeypatch) -> None:
    monkeypatch.delenv("PII_GLINER_ENABLED", raising=False)
    assert gliner_enabled() is False


@pytest.mark.parametrize(
    "value,expected",
    [
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("yes", True),
        ("false", False),
        ("0", False),
        ("no", False),
        ("", False),
    ],
)
def test_gliner_enabled_parsing(monkeypatch, value: str, expected: bool) -> None:
    monkeypatch.setenv("PII_GLINER_ENABLED", value)
    assert gliner_enabled() is expected


def test_gliner_threshold_default_and_env(monkeypatch) -> None:
    monkeypatch.delenv("PII_GLINER_THRESHOLD", raising=False)
    assert gliner_threshold() == 0.6
    monkeypatch.setenv("PII_GLINER_THRESHOLD", "0.75")
    assert gliner_threshold() == 0.75
    monkeypatch.setenv("PII_GLINER_THRESHOLD", "not-a-float")
    assert gliner_threshold() == 0.6


# ---------------------------------------------------------------------------
# Integration tests — require PII_GLINER_TESTS=1 + model
# ---------------------------------------------------------------------------


@pytest.fixture
def gliner_analyzer(monkeypatch):
    """Build a fresh analyzer with GLiNER enabled; clear cache on teardown."""
    from app.analyzer import get_analyzer

    monkeypatch.setenv("PII_GLINER_ENABLED", "true")
    get_analyzer.cache_clear()
    try:
        yield get_analyzer()
    finally:
        get_analyzer.cache_clear()


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_gliner_catches_person_in_huisarts_de_groot(gliner_analyzer) -> None:
    text = "huisarts De Groot"
    results = gliner_analyzer.analyze(text=text, language="nl")
    person_spans = [
        text[r.start : r.end]
        for r in results
        if r.entity_type == "PERSON" and "Groot" in text[r.start : r.end]
    ]
    assert person_spans, f"expected PERSON covering De Groot; got {results!r}"


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_gliner_does_not_flag_ik_as_person(gliner_analyzer) -> None:
    text = "Ik gebruik prednison 5 mg"
    results = gliner_analyzer.analyze(text=text, language="nl")
    ik_person = [
        r
        for r in results
        if r.entity_type == "PERSON" and text[r.start : r.end].strip().casefold() == "ik"
    ]
    assert ik_person == [], f"'Ik' must not be PERSON; got {results!r}"


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_gliner_does_not_flag_hospital_names(gliner_analyzer) -> None:
    text = "afdeling Stroke Care van het UMCG"
    results = gliner_analyzer.analyze(text=text, language="nl")
    leaked = [
        r
        for r in results
        if "Stroke Care" in text[r.start : r.end] or "UMCG" in text[r.start : r.end]
    ]
    assert leaked == [], (
        f"no spans on 'Stroke Care'/'UMCG' expected; got "
        f"{[(text[r.start:r.end], r.entity_type, getattr(getattr(r, 'analysis_explanation', None), 'recognizer', None)) for r in leaked]!r}"
    )
