"""
Email addresses whose ``@`` is percent-encoded.

Production measurement 01-08-2026: 24 partial leaks, all from shadowlab's
``embedded_url`` template. An address that travels through a query string
is written ``ruben.aardenburg%40example.nl``, and Presidio's predefined
``EmailRecognizer`` requires a literal ``@``. What matched instead was
``URL`` on the fragment ``40example.nl`` — so the local part, which is
the identifying half (``voornaam.achternaam``), stayed in the text.

This recognizer accepts ``@`` or ``%40`` and nothing else. Percent-
decoding the whole document beforehand was the alternative and was
rejected: ``%40`` is three characters and ``@`` is one, so every offset
after the first escape would have to be remapped, and the vault would
store a value that never appears in the source text. Widening one
character class costs nothing by comparison.

Presidio's ``EmailRecognizer`` stays registered, unlike the IBAN case
(see ``nl_iban``). Both emit ``EMAIL_ADDRESS``, so there is no
type-lottery when two recognizers claim the same span — for a literal
``@`` Presidio's stricter pattern scores 1.0 and duplicate removal drops
ours. We only ever fill the ``%40`` gap.

Score 0.9 is deliberately high: it must outrank the ``URL`` span (0.5)
that would otherwise win the overlap and tokenise only the domain half.
"""

from presidio_analyzer import Pattern, PatternRecognizer


class DutchEmailRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern(
            "e-mail met literal of percent-encoded @",
            r"[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            0.9,
        ),
    ]
    CONTEXT = ["email", "e-mail", "mail", "mailadres", "emailadres"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="EMAIL_ADDRESS",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
        )
