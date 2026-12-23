"""
Burgerservicenummer (BSN) — Dutch citizen service number.

Format: 8 or 9 digits, optionally written as three groups of three with a
*uniform* separator (space, dot or hyphen) — ``999 988 487``, ``999.997.373``,
``999-997-373``. Mixed separators (``999.997-373``) are not a Dutch notation
and are rejected by the pattern's backreference. Validity is checked with
the elfproef:
  sum(d_i * w_i) for weights [9, 8, 7, 6, 5, 4, 3, 2, -1] mod 11 == 0
The leftmost digit is implicitly 0 for an 8-digit BSN.

An RSIN is *also* 9 digits and uses the same elfproef, so the number alone
can never separate the two — only nearby context can (see ``nl_rsin``).
The elfproef therefore only ever *rejects* here: a passing number returns
``None`` ("no verdict") so the pattern score plus Presidio's context boost
decide. Returning ``True`` would pin the score to MAX_SCORE and make BSN
indistinguishable from RSIN. BSN outranks RSIN without context, because an
unqualified elfproef number is far more likely to belong to a citizen.

Notation variants: both the compact and the 3-3-3 pattern feed the same
``validate_result``, which strips non-digits before the elfproef. Money
amounts of the shape ``100.000.000`` match the grouped pattern but fail the
elfproef ~10 of 11 times; the rare elfproef-valid money collision is
accepted residual over-redaction.
"""

from presidio_analyzer import Pattern, PatternRecognizer


def passes_elfproef(value: str) -> bool:
    digits = [int(c) for c in value if c.isdigit()]
    if len(digits) not in (8, 9):
        return False
    if len(digits) == 8:
        digits = [0, *digits]
    if all(d == 0 for d in digits):
        return False  # 000000000 satisfies the math but isn't an issued BSN
    weights = [9, 8, 7, 6, 5, 4, 3, 2, -1]
    return sum(d * w for d, w in zip(digits, weights, strict=True)) % 11 == 0


class DutchBSNRecognizer(PatternRecognizer):
    # 0.4 base: the default reading of a bare elfproef number, and above
    # RSIN's 0.2. A nearby "bsn"/"burgerservicenummer" lifts it to 0.75.
    # Grouped 3-3-3 notation uses the same base score; mixed separators
    # are excluded via the backreference on the separator group.
    PATTERNS = [
        Pattern("BSN (8-9 digits)", r"\b\d{8,9}\b", 0.4),
        Pattern(
            "BSN (3-3-3 grouped)",
            r"\b\d{3}([.\- ])\d{3}\1\d{3}\b",
            0.4,
        ),
    ]
    CONTEXT = ["bsn", "burgerservicenummer", "sofinummer"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="NL_BSN",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
        )

    def validate_result(self, pattern_text: str) -> bool | None:
        """``False`` rejects outright; ``None`` leaves the verdict to the
        pattern score and context boost. Never ``True`` — see module docstring.

        Handles compact and 3-3-3 grouped matches: strip non-digits, then
        run the elfproef on the remaining 8/9 digits. Invalid checksums
        (including money-shaped ``100.000.000``) return ``False``.
        """
        digits = "".join(c for c in pattern_text if c.isdigit())
        if not passes_elfproef(digits):
            return False
        return None
