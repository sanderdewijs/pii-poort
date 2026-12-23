"""
Dutch phone numbers. Mobile (06.../+316...) is high-confidence; landline
is lower because plain ``0XX-XXXXXXX`` patterns also match a lot of
noise (year ranges, IDs).

Grouped digits (production measurement 07-08-2026)
--------------------------------------------------
Both original patterns require the eight subscriber digits to be
contiguous. Shadowlab's ``mangled_phone_intl`` template writes them the
way people actually type an international number — ``+31 6 0662 9267`` —
and that matched *nothing*: 7 partial leaks in a row where only a stray
digit group was redacted by an unrelated recognizer. The third pattern
below accepts arbitrary grouping of those digits.

Loosening the grouping is not free: ``06-07-1958`` (a date) and
``06-07-1958 12`` now have the same shape as a phone number, so the
pattern alone cannot decide. ``validate_result`` adds the two checks that
separate them:

1. **Digit count.** Normalised to national form the number must be
   exactly ten digits starting with ``06``. Rejects ``06-07-1958`` (8).
2. **Homogeneous separators.** Every space/hyphen inside the match must
   be the same character. A phone number is written with one separator
   style; ``06-07-1958 12`` mixes them, which is what a date followed by
   an unrelated number looks like. This is the check that catches the
   ten-digit dates rule 1 lets through.

Mobile-only on purpose: a generic grouped pattern would swallow
``020-1234567`` and every landline-shaped ID with it.

Validator scope
---------------
Presidio calls ``validate_result`` for *every* pattern of a recognizer
without saying which one matched. The landline branch must therefore fall
through to ``None`` — anything that does not normalise to a ``06`` number
is not this validator's business. Returning ``False`` there would
silently delete landline detection, which no test would notice because
the landline pattern would still *match*; only the score would vanish.
"""

import re

from presidio_analyzer import Pattern, PatternRecognizer

_SEPARATORS = re.compile(r"[\s-]")
"""Every separator a Dutch phone number is conventionally written with."""

_TRUNK_PREFIX = re.compile(r"^(?:\+31|0031)")
"""International prefix, replaced by the national trunk ``0`` before counting."""

_PAREN_ZERO = re.compile(r"\(0\)")
"""The optional trunk zero in ``+31 (0)6 …`` — dropped, never counted."""


def national_digits(pattern_text: str) -> str:
    """Reduce a written phone number to bare national-form digits.

    ``+31 (0)6 12 34 56 78`` and ``06-12345678`` both become
    ``0612345678``. Returns only digits, so any separator style collapses.
    """
    stripped = _PAREN_ZERO.sub("", pattern_text)
    national = _TRUNK_PREFIX.sub("0", stripped.strip())
    return "".join(char for char in national if char.isdigit())


def has_mixed_separators(pattern_text: str) -> bool:
    """True when the match uses more than one separator character."""
    return len(set(_SEPARATORS.findall(pattern_text))) > 1


class DutchPhoneRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern(
            "NL mobiel",
            r"(?:\+31\s?6|\b06)[\s\-]?\d{8}\b",
            0.85,
        ),
        Pattern(
            "NL vast",
            r"(?:\+31\s?|\b0)\d{1,3}[\s\-]\d{6,7}\b",
            0.55,
        ),
        # Grouped subscriber digits — see module docstring. Scored below
        # the compact mobile pattern so that an identical span keeps the
        # 0.85 verdict via Presidio's duplicate removal.
        Pattern(
            "NL mobiel gegroepeerd",
            r"(?:\+31[\s-]?(?:\(0\)[\s-]?)?6|\b06)(?:[\s-]?\d{2,4}){2,4}\b",
            0.6,
        ),
    ]
    CONTEXT = ["telefoon", "tel", "mobiel", "telefoonnummer", "bellen"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="NL_PHONE",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
        )

    def validate_result(self, pattern_text: str) -> bool | None:
        """``False`` rejects outright; ``None`` leaves the verdict to the
        pattern score and context boost. Never ``True`` — a bare match is
        never confident enough to force MAX_SCORE.

        Only mobile-shaped matches are judged here; see "Validator scope"
        in the module docstring for why the landline branch must return
        ``None`` rather than ``False``.
        """
        digits = national_digits(pattern_text)
        if not digits.startswith("06"):
            return None
        if len(digits) != 10:
            return False
        if has_mixed_separators(pattern_text):
            return False
        return None
