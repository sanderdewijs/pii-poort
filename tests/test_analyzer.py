"""Unit tests for filter_entities() composing entity_types/excluded_entity_types
into the allow-list passed to AnalyzerEngine.analyze(), and for score_threshold().
No Presidio/spaCy load needed — a stub stands in for the analyzer."""

from __future__ import annotations

from app.analyzer import filter_entities, score_threshold


class StubAnalyzer:
    def get_supported_entities(self, language: str | None = None) -> list[str]:
        return ["PERSON", "NL_POSTCODE", "NL_BSN", "DATE_TIME"]


def test_no_entity_types_and_no_exclusion_returns_none(monkeypatch) -> None:
    monkeypatch.setenv("REDACT_DATE_TIME", "true")

    assert filter_entities(StubAnalyzer(), None, None) is None


def test_excluded_entity_types_removes_from_full_supported_set(monkeypatch) -> None:
    monkeypatch.setenv("REDACT_DATE_TIME", "true")

    result = filter_entities(StubAnalyzer(), None, ["NL_POSTCODE"])

    assert set(result) == {"PERSON", "NL_BSN", "DATE_TIME"}


def test_excluded_entity_types_composes_with_entity_types_allow_list(monkeypatch) -> None:
    monkeypatch.setenv("REDACT_DATE_TIME", "true")

    result = filter_entities(StubAnalyzer(), ["PERSON", "NL_POSTCODE"], ["NL_POSTCODE"])

    assert set(result) == {"PERSON"}


def test_unknown_excluded_type_is_ignored(monkeypatch) -> None:
    monkeypatch.setenv("REDACT_DATE_TIME", "true")

    result = filter_entities(StubAnalyzer(), ["PERSON"], ["NOT_A_REAL_TYPE"])

    assert result == ["PERSON"]


def test_date_time_toggle_still_applies_alongside_exclusion(monkeypatch) -> None:
    monkeypatch.setenv("REDACT_DATE_TIME", "false")

    result = filter_entities(StubAnalyzer(), None, ["NL_POSTCODE"])

    assert set(result) == {"PERSON", "NL_BSN"}


def test_score_threshold_default_is_0_4(monkeypatch) -> None:
    monkeypatch.delenv("PII_SCORE_THRESHOLD", raising=False)

    assert score_threshold() == 0.4


def test_score_threshold_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("PII_SCORE_THRESHOLD", "0.9")

    assert score_threshold() == 0.9


def test_score_threshold_invalid_falls_back_to_0_4(monkeypatch) -> None:
    monkeypatch.setenv("PII_SCORE_THRESHOLD", "abc")

    assert score_threshold() == 0.4
