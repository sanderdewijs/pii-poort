"""
Dutch insurance policy number (polisnummer) — letter prefix + digit run.

Production measurement 01-08-2026: POLIS was a total blind spot on the
300-canary set (24% strict recall, 0% vangnet). Canary values look like
``ZP2728882`` (``ZP`` + 7 digits) with the context word ``polis`` nearby;
nothing in the stack recognised that shape.

Pattern: 2–3 uppercase letters, optional single space or hyphen, then
6–9 digits. Real polisnummers are conventionally uppercase; the letter
part is therefore matched case-SENSITIVELY — same lesson as the postcode
recognizer (see ``nl_postcode``). Presidio's PatternRecognizer defaults
to ``re.IGNORECASE``; we drop that flag so lowercase word+digits combos
(``zp2728882``, product codes, etc.) do not match. Short digit runs
(``COVID-19``, ``B12``, ``A2024``) fall under the 6-digit minimum.

Base score 0.5 clears the default service threshold (0.4) without context,
so embedded/mangled canary tiers that omit ``polis`` still redacts.

Label-greediness guard: the optional separator lets the pattern swallow
administrative labels before a number (``BSN 999990111``, ``KVK 12345678``).
Overlap-trim then hands the digits to NL_BSN/NL_KVK but leaves the bare
label as a POLIS remnant. ``validate_result`` rejects a match only when
there is a space/hyphen between letters and digits *and* the letter prefix
is in a deny-list of known non-polis labels. Contiguous runs
(``ZP2728882``, even ``BSN999990111``) are never rejected — the latter is
accepted over-redaction because NL_BSN needs a word boundary before the
digits and cannot fire inside a mashed token.
"""

import re

from presidio_analyzer import Pattern, PatternRecognizer

# Presidio default is DOTALL|MULTILINE|IGNORECASE; omit IGNORECASE so
# [A-Z] stays uppercase-only (see module docstring).
_CASE_SENSITIVE_FLAGS = re.DOTALL | re.MULTILINE

# Letter prefixes that, when separated from the digits by space or hyphen,
# are administrative labels rather than insurance-issuer codes. Compared
# case-sensitively — the pattern is uppercase-only anyway.
_LABEL_DENYLIST = {
    "BSN",
    "KVK",
    "NR",
    "REF",
    "DOS",
    "TEL",
    "FAX",
    "AGB",
    "ID",
}

_PREFIX_WITH_SEPARATOR = re.compile(r"^([A-Z]{2,3})[ -]")


def has_disqualifying_label(pattern_text: str) -> bool:
    """True when the match is a deny-listed label + separator + digits.

    Contiguous matches (no space/hyphen between letters and digits) always
    return False — mirrors ``has_disqualifying_suffix`` on the postcode
    recognizer (reject-only guard, never a positive verdict).
    """
    match = _PREFIX_WITH_SEPARATOR.match(pattern_text)
    if match is None:
        return False
    return match.group(1) in _LABEL_DENYLIST


class DutchPolisRecognizer(PatternRecognizer):
    PATTERNS = [
        # Case-sensitive letters on purpose — see module docstring.
        Pattern(
            "NL polisnummer",
            r"\b[A-Z]{2,3}[ -]?\d{6,9}\b",
            0.5,
        ),
    ]
    CONTEXT = [
        "polis",
        "polisnummer",
        "verzekering",
        "verzekeringsnummer",
        "zorgverzekeraar",
        "verzekerde",
        "relatienummer",
    ]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="POLIS",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
            global_regex_flags=_CASE_SENSITIVE_FLAGS,
        )

    def validate_result(self, pattern_text: str) -> bool | None:
        """``False`` rejects outright; ``None`` leaves the verdict to the
        pattern score and context boost. Never ``True`` — a validator True
        would pin the score to MAX_SCORE, which we do not want for a bare
        pattern match (same convention as BSN/RSIN and postcode)."""
        if has_disqualifying_label(pattern_text):
            return False
        return None
