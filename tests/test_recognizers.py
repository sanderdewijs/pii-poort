"""
Pure-validator tests. We don't run them through Presidio Analyzer here —
that would require spaCy. These validate the building-block functions
that the recognizers delegate to.
"""

import pytest

from app.recognizers.nl_bsn import DutchBSNRecognizer, passes_elfproef
from app.recognizers.nl_iban import passes_mod97
from app.recognizers.nl_postcode import DutchPostcodeRecognizer, has_disqualifying_suffix
from app.recognizers.nl_rsin import DutchRSINRecognizer

# presidio_analyzer.context_aware_enhancers.LemmaContextAwareEnhancer default.
CONTEXT_BOOST = 0.35


# 11-proef BSN test set: hand-verified values.
VALID_BSN = ["999990111", "999990123", "999990135"]
INVALID_BSN = ["111111111", "000000000", "12345678", "987654321"]


@pytest.mark.parametrize("bsn", VALID_BSN)
def test_bsn_elfproef_accepts_valid(bsn: str) -> None:
    assert passes_elfproef(bsn) is True


@pytest.mark.parametrize("bsn", INVALID_BSN)
def test_bsn_elfproef_rejects_invalid(bsn: str) -> None:
    assert passes_elfproef(bsn) is False


def test_bsn_elfproef_handles_8_digit_with_implicit_leading_zero() -> None:
    # 12345678 → padded to 012345678; weights × digits mod 11
    # Compute expected: 0*9+1*8+2*7+3*6+4*5+5*4+6*3+7*2+8*-1
    #                 =   8 + 14 + 18 + 20 + 20 + 18 + 14 - 8 = 104 → 104 % 11 = 5
    # → invalid, which proves we're applying the weights correctly.
    assert passes_elfproef("12345678") is False


VALID_IBAN = [
    "NL91ABNA0417164300",  # Wikipedia example
    "NL91 ABNA 0417 1643 00",  # spaces tolerated
]
INVALID_IBAN = [
    "NL00ABNA0417164300",  # bad check digits
    "DE89370400440532013000",  # German, not NL
    "NL91ABNA",  # too short
]


@pytest.mark.parametrize("iban", VALID_IBAN)
def test_iban_mod97_accepts_valid(iban: str) -> None:
    assert passes_mod97(iban) is True


@pytest.mark.parametrize("iban", INVALID_IBAN)
def test_iban_mod97_rejects_invalid(iban: str) -> None:
    assert passes_mod97(iban) is False


# --- BSN/RSIN disambiguation -------------------------------------------------
#
# Both are 9 digits behind the same elfproef, so the number alone cannot
# separate them. Returning True from validate_result would pin both to
# MAX_SCORE (pattern_recognizer.py:237) and make the winner arbitrary —
# which is how a "BSN 999990111" once came out as NL_RSIN.


@pytest.mark.parametrize(
    "recognizer",
    [DutchBSNRecognizer(), DutchRSINRecognizer()],
    ids=["bsn", "rsin"],
)
def test_valid_elfproef_returns_no_verdict_so_context_can_decide(recognizer) -> None:
    assert recognizer.validate_result("999990111") is None


@pytest.mark.parametrize(
    "recognizer",
    [DutchBSNRecognizer(), DutchRSINRecognizer()],
    ids=["bsn", "rsin"],
)
def test_failed_elfproef_is_rejected_outright(recognizer) -> None:
    assert recognizer.validate_result("111111111") is False


# Grouped 3-3-3 notation (dot / hyphen / space) — same validator path as compact.
VALID_GROUPED_BSN = ["999.997.373", "999-997-373", "999 997 373"]
INVALID_GROUPED = [
    "123.456.789",  # elfproef fails
    "100.000.000",  # money-shaped; elfproef fails
]


@pytest.mark.parametrize("text", VALID_GROUPED_BSN)
def test_bsn_validate_accepts_grouped_notation(text: str) -> None:
    assert DutchBSNRecognizer().validate_result(text) is None


@pytest.mark.parametrize("text", INVALID_GROUPED)
def test_bsn_validate_rejects_grouped_invalid_or_money(text: str) -> None:
    assert DutchBSNRecognizer().validate_result(text) is False


def test_bsn_validate_rejects_mixed_separators_even_if_digits_valid() -> None:
    # Pattern must not match mixed separators; if someone calls validate on
    # such text, digit-stripping still applies the elfproef (valid digits → None).
    # The recognizer pattern itself excludes mixed forms — covered in analyzer tests.
    assert DutchBSNRecognizer().validate_result("999.997-373") is None


def test_bsn_grouped_and_compact_patterns_share_base_score() -> None:
    scores = {p.score for p in DutchBSNRecognizer().patterns}
    assert scores == {0.4}


def test_bsn_outranks_rsin_on_a_bare_number() -> None:
    # An unqualified elfproef number is far more likely a citizen's BSN.
    bsn_score = DutchBSNRecognizer().patterns[0].score
    rsin_score = DutchRSINRecognizer().patterns[0].score
    assert bsn_score > rsin_score


def test_rsin_with_context_outranks_a_context_free_bsn() -> None:
    # Presidio's LemmaContextAwareEnhancer adds 0.35 for a context hit.
    rsin_with_context = DutchRSINRecognizer().patterns[0].score + CONTEXT_BOOST
    assert rsin_with_context > DutchBSNRecognizer().patterns[0].score


# --- NL_POSTCODE dosage/stopword false positives -----------------------------
#
# The bare regex also matches a dosage ("1000mg") or a year followed by a
# short word ("1978 en") — observed live against the real analyzer.
# validate_result() rejects those trailing two-letter pairs outright.

DOSAGE_AND_STOPWORD_FALSE_POSITIVES = ["1000mg", "1000 mg", "1978 en", "500 ml", "80 kg"]

# Includes postcodes whose (uppercase) letter pair happens to spell a word
# that's also in _DISQUALIFYING_SUFFIXES lowercase — these were wrongly
# rejected in production before the check became case-sensitive.
REAL_POSTCODES = ["1012 AB", "3512JE", "1000 AB", "1012 EN", "3811 ER", "9711 GR"]


@pytest.mark.parametrize("text", DOSAGE_AND_STOPWORD_FALSE_POSITIVES)
def test_disqualifying_suffix_flags_dosage_and_stopword_false_positives(text: str) -> None:
    assert has_disqualifying_suffix(text) is True


@pytest.mark.parametrize("text", REAL_POSTCODES)
def test_disqualifying_suffix_leaves_real_postcodes_alone(text: str) -> None:
    assert has_disqualifying_suffix(text) is False


@pytest.mark.parametrize("text", DOSAGE_AND_STOPWORD_FALSE_POSITIVES)
def test_postcode_validate_result_rejects_dosage_and_stopword_false_positives(text: str) -> None:
    assert DutchPostcodeRecognizer().validate_result(text) is False


@pytest.mark.parametrize("text", REAL_POSTCODES)
def test_postcode_validate_result_leaves_real_postcodes_to_context_and_score(text: str) -> None:
    assert DutchPostcodeRecognizer().validate_result(text) is None


def test_uppercase_dosage_is_an_accepted_regression() -> None:
    # A dosage typed in caps ("1000 MG") no longer matches the lowercase
    # denylist and is over-redacted as a postcode instead. That's the
    # deliberate trade: over-redaction garbles text but never leaks,
    # whereas rejecting real uppercase postcodes (1012 EN, 3811 ER, 9711 GR)
    # would be a genuine miss. See the module docstring.
    assert has_disqualifying_suffix("1000 MG") is False


# --- POLIS (Dutch insurance policy number) -----------------------------------
#
# Pattern-only checks via PatternRecognizer.analyze — no spaCy needed.
# Case-sensitive letters (Presidio IGNORECASE stripped); base score 0.5.


from app.recognizers.nl_polis import (  # noqa: E402
    DutchPolisRecognizer,
    has_disqualifying_label,
)

POLIS_VALUE = "ZP2728882"


def _polis_hits(text: str) -> list:
    return DutchPolisRecognizer().analyze(text=text, entities=["POLIS"])


def test_polis_bare_match_scores_at_or_above_service_threshold() -> None:
    hits = _polis_hits(POLIS_VALUE)
    assert hits, "bare ZP2728882 must match"
    assert hits[0].score >= 0.4
    assert hits[0].entity_type == "POLIS"
    assert POLIS_VALUE[hits[0].start : hits[0].end] == POLIS_VALUE


@pytest.mark.parametrize(
    "text,expected",
    [
        ("ZP 2728882", "ZP 2728882"),
        ("CZ-1234567", "CZ-1234567"),
    ],
)
def test_polis_optional_space_or_hyphen_matches(text: str, expected: str) -> None:
    hits = _polis_hits(text)
    assert hits
    assert text[hits[0].start : hits[0].end] == expected


@pytest.mark.parametrize(
    "text",
    [
        "zp2728882",  # lowercase letters — case-sensitive on purpose
        "COVID-19",  # only 2 digits
        "B12",  # only 2 digits, 1 letter
        "kamer A2024",  # only 4 digits
    ],
)
def test_polis_rejects_lowercase_and_short_digit_runs(text: str) -> None:
    assert _polis_hits(text) == []


# Label-greediness: separated deny-listed prefixes (BSN, KVK, …) must not
# become POLIS; contiguous issuer codes and non-label prefixes still match.


@pytest.mark.parametrize(
    "text",
    [
        "BSN 999990111",
        "KVK 12345678",
        "NR 123456",
        "REF-1234567",
        "TEL 061234567",
    ],
)
def test_polis_validate_result_rejects_separated_deny_listed_labels(text: str) -> None:
    assert has_disqualifying_label(text) is True
    assert DutchPolisRecognizer().validate_result(text) is False
    assert _polis_hits(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "ZP 2728882",
        "CZ-1234567",
        "ZP2728882",
        "BSN999990111",  # contiguous: no separator → not disqualified
    ],
)
def test_polis_validate_result_leaves_non_labels_and_contiguous(text: str) -> None:
    assert has_disqualifying_label(text) is False
    assert DutchPolisRecognizer().validate_result(text) is None
    assert _polis_hits(text), f"expected POLIS hit for {text!r}"


# --- NL_PHONE with grouped subscriber digits ---------------------------------
#
# Pattern-only checks via PatternRecognizer.analyze — no spaCy needed.
# The grouped pattern trades precision for the "+31 6 0662 9267" writing
# style; validate_result carries that trade. See the module docstring.


from app.recognizers.nl_phone import (  # noqa: E402
    DutchPhoneRecognizer,
    has_mixed_separators,
    national_digits,
)


def _phone_hits(text: str) -> list:
    return DutchPhoneRecognizer().analyze(text=text, entities=["NL_PHONE"])


@pytest.mark.parametrize(
    "text,expected",
    [
        ("+31 6 0662 9267", "0606629267"),  # the shadowlab mangled form
        ("+31 (0)6 12 34 56 78", "0612345678"),
        ("0031 6 1234 5678", "0612345678"),
        ("06-12345678", "0612345678"),
        ("06 123 456 78", "0612345678"),
    ],
)
def test_national_digits_collapses_every_separator_style(
    text: str, expected: str
) -> None:
    assert national_digits(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "+31 6 0662 9267",
        "+31 (0)6 12 34 56 78",
        "06 123 456 78",
        "06-12-34-56-78",
        "06-12345678",
        "+31 6 87654321",  # gc-016
    ],
)
def test_grouped_pattern_matches_written_mobile_numbers(text: str) -> None:
    hits = _phone_hits(text)
    assert hits, f"expected NL_PHONE hit for {text!r}"
    assert text[hits[0].start : hits[0].end] == text


@pytest.mark.parametrize(
    "text",
    [
        "06-07-1958",  # a date: only 8 digits
        "06 12 3456",  # too short
        "zaal 06 12 3456",
    ],
)
def test_grouped_pattern_rejects_short_digit_runs(text: str) -> None:
    assert _phone_hits(text) == []


def test_mixed_separators_reject_a_ten_digit_date() -> None:
    """``06-07-1958 12`` survives the digit count; only the separator
    check tells it apart from a phone number."""
    assert national_digits("06-07-1958 12") == "0607195812"
    assert has_mixed_separators("06-07-1958 12") is True
    assert DutchPhoneRecognizer().validate_result("06-07-1958 12") is False
    assert _phone_hits("06-07-1958 12") == []


@pytest.mark.parametrize("text", ["020-1234567", "030 1234567", "+31 20 123456"])
def test_phone_validator_leaves_landline_alone(text: str) -> None:
    """Regression guard: validate_result runs for every pattern of the
    recognizer, so the landline branch must fall through to ``None``.
    Returning ``False`` here would silently delete landline detection."""
    assert DutchPhoneRecognizer().validate_result(text) is None
    assert _phone_hits(text), f"expected NL_PHONE hit for {text!r}"


def test_compact_mobile_keeps_its_higher_score_when_both_patterns_match() -> None:
    """``06-12345678`` matches the compact (0.85) and grouped (0.6)
    patterns on the same span; duplicate removal must keep 0.85."""
    hits = _phone_hits("06-12345678")
    assert len(hits) == 1
    assert hits[0].score == pytest.approx(0.85)
