"""
Dutch postal code — 4 digits (first non-zero) + optional space + 2 letters.
No checksum is possible, so recall leans on context words to lift the score.

Without a guard, the same shape also matches a dosage ("1000mg") or a bare
year followed by a short word ("1978 en") — the regex's trailing two letters
happily consume a unit or a stopword. validate_result() rejects those
trailing pairs outright — but a real Dutch postcode's letter pair is drawn
from the whole alphabet and isn't rare enough to overlap with common
two-letter units/stopwords (EN, ER, GR, AL, IN, IE, ... are all valid postal
codes). Case is the signal that actually separates them: a postcode is
conventionally typed uppercase ("1012 EN"), a dosage/stopword lowercase
("1000 mg", "1978 en"). The check is therefore case-SENSITIVE on purpose —
comparing lowercased text here would reject real postcodes ending in any of
those letter pairs regardless of context, which measurably happened in
production (1012 EN, 3811 ER, 9711 GR all missed). The one accepted
regression is a dosage typed in caps ("1000 MG"): that over-redacts rather
than leaks, which is the cheap failure mode for a redactor.
"""

from presidio_analyzer import Pattern, PatternRecognizer

# Two-letter suffixes that disqualify an otherwise-matching span: dosage/
# measurement units and short Dutch function words that commonly trail a
# bare number in medical free text. Matched case-sensitively — see module
# docstring for why.
_DISQUALIFYING_SUFFIXES = {
    "mg", "ml", "kg", "cm", "mm", "dl", "cl", "cc", "ie", "iu", "gr",
    "en", "of", "op", "in", "is", "te", "er", "na", "zo", "al", "ja", "nu", "ze", "we",
}


def has_disqualifying_suffix(pattern_text: str) -> bool:
    return pattern_text[-2:] in _DISQUALIFYING_SUFFIXES


class DutchPostcodeRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern("NL postcode", r"\b[1-9][0-9]{3}\s?[A-Za-z]{2}\b", 0.5),
    ]
    CONTEXT = ["postcode", "adres", "woonplaats"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="NL_POSTCODE",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
        )

    def validate_result(self, pattern_text: str) -> bool | None:
        """``False`` rejects outright; ``None`` leaves the verdict to the
        pattern score and context boost. Never ``True`` — a bare match is
        never confident enough to force MAX_SCORE."""
        if has_disqualifying_suffix(pattern_text):
            return False
        return None
