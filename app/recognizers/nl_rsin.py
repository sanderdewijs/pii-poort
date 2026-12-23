"""
RSIN — fiscaal nummer voor rechtspersonen, 9 digits, same elfproef as BSN.

The number alone is indistinguishable from a BSN, so only nearby context
words ("rsin", "fiscaal nummer") can tell them apart. That means the
elfproef may only *reject* here: returning ``True`` would pin the score to
MAX_SCORE, drowning out both the deliberately low pattern score and the
context boost this recognizer depends on — which is exactly how a
"BSN 999990111" ended up tokenized as NL_RSIN.

Scores: 0.2 bare (below BSN's 0.4, so BSN wins an unqualified number),
0.55 with context (above BSN's context-free 0.4, so RSIN wins when the
document says so).
"""

from presidio_analyzer import Pattern, PatternRecognizer

from app.recognizers.nl_bsn import passes_elfproef


class DutchRSINRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern("RSIN 9 digits", r"\b\d{9}\b", 0.2),
    ]
    CONTEXT = ["rsin", "fiscaal nummer", "fiscaalnummer"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="NL_RSIN",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
        )

    def validate_result(self, pattern_text: str) -> bool | None:
        """``False`` rejects outright; ``None`` leaves the verdict to the
        pattern score and context boost. Never ``True`` — see module docstring."""
        if not passes_elfproef(pattern_text):
            return False
        return None
