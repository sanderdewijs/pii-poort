"""
Kamer van Koophandel (KvK) registration number — 8 digits.

Plain 8-digit sequences are far too common to flag without context, so we
only accept them when a KvK-related word sits nearby; Presidio's context
boost handles that lift.
"""

from presidio_analyzer import Pattern, PatternRecognizer


class DutchKVKRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern("KvK 8 digits", r"\b\d{8}\b", 0.2),
    ]
    CONTEXT = ["kvk", "kamer van koophandel", "kvk-nummer", "kvknummer"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="NL_KVK",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
        )
