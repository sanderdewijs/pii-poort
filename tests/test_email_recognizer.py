"""
Pattern-only tests for the percent-encoded email gap. No spaCy needed —
``PatternRecognizer.analyze`` runs the regex on its own.
"""

import pytest

from app.recognizers.nl_email import DutchEmailRecognizer


def _email_hits(text: str) -> list:
    return DutchEmailRecognizer().analyze(text=text, entities=["EMAIL_ADDRESS"])


@pytest.mark.parametrize(
    "text,expected",
    [
        ("ruben.aardenburg%40example.nl", "ruben.aardenburg%40example.nl"),
        ("nadia.ravensbergen%40example.nl", "nadia.ravensbergen%40example.nl"),
        (
            "GET /zoek?email=thijs.hooijberg%40example.nl&pagina=2 200",
            "thijs.hooijberg%40example.nl",
        ),
        ("t.jansen84@example.nl", "t.jansen84@example.nl"),
    ],
)
def test_encoded_and_literal_at_both_match(text: str, expected: str) -> None:
    hits = _email_hits(text)
    assert hits, f"expected EMAIL_ADDRESS hit for {text!r}"
    assert text[hits[0].start : hits[0].end] == expected


def test_local_part_is_not_swallowed_by_the_greedy_class() -> None:
    """``%`` is a legal local-part character, so the greedy class can eat
    the separator it is looking for. Backtracking must still split at the
    ``%40`` — otherwise the identifying half stays in the text, which is
    exactly the leak this recognizer exists for."""
    text = "ruben.aardenburg%40example.nl"
    hits = _email_hits(text)
    assert text[hits[0].start : hits[0].end] == text


@pytest.mark.parametrize(
    "text",
    [
        "40example.nl",  # the URL fragment that used to win the overlap
        "100%40 graden",  # percentage, no domain follows
        "gewoon wat tekst zonder adres",
    ],
)
def test_non_addresses_are_left_alone(text: str) -> None:
    assert _email_hits(text) == []


def test_score_outranks_the_url_span_it_has_to_beat() -> None:
    """Presidio's UrlRecognizer claims ``40example.nl`` at 0.5. Ours must
    win the overlap or only the domain half gets tokenised."""
    hits = _email_hits("ruben.aardenburg%40example.nl")
    assert hits[0].score == pytest.approx(0.9)
