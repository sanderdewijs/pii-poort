"""
IBAN-herkenning met ``NL_IBAN`` als entiteitstype.

Tot 2026-08-07 stond hier een eigen ``NL``-only patroon náást Presidio's
ingebouwde ``IbanRecognizer``. Beide vuurden op een Nederlands IBAN met
exact dezelfde score (1.00), waardoor de overlap-resolutie geen deterministische
winnaar had: dezelfde rekening kwam de ene keer als ``NL_IBAN`` en de andere
keer als ``IBAN_CODE`` in de vault, met wisselende tokens voor één waarde.
Gevonden op 2026-08-07 via de golden corpus, die per run een andere strikte
recall voor NL_IBAN rapporteerde (0 tot 3 van de 3).

Nu is er nog één IBAN-check: Presidio's recognizer, met ons entiteitstype en
Nederlandse contextwoorden. Dat is bewust de brede in plaats van de NL-only
variant — hij dekt ook Belgische en Duitse rekeningen, die de NL-only versie
volledig liet lopen, en hij is níet losser: hij valideert tegen landspecifieke
formaatpatronen én de check digits.

``passes_mod97`` blijft hier staan; de canary-generator gebruikt hem om te
controleren dat gegenereerde IBAN's geldig zijn.
"""

import re

from presidio_analyzer.predefined_recognizers import IbanRecognizer


def passes_mod97(iban: str) -> bool:
    cleaned = iban.replace(" ", "").upper()
    if len(cleaned) != 18 or not cleaned.startswith("NL"):
        return False
    rearranged = cleaned[4:] + cleaned[:4]
    # Letters → numeric (A=10, B=11, ...)
    numeric = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    try:
        return int(numeric) % 97 == 1
    except ValueError:
        return False


CONTEXT = ["iban", "rekeningnummer", "bankrekening", "banknummer", "rekening"]


class DutchIBANRecognizer(IbanRecognizer):
    """Presidio's IBAN-recognizer met ons entiteitstype en NL-contextwoorden.

    Registreer deze *in plaats van* de voorgedefinieerde ``IbanRecognizer``;
    zie ``get_analyzer`` in ``app.analyzer``. Draaien ze samen, dan claimen ze
    dezelfde span met dezelfde score en is de winnaar willekeurig.
    """

    def __init__(self) -> None:
        super().__init__(
            supported_entity="NL_IBAN",
            supported_language="nl",
            context=CONTEXT,
            # Presidio draait dit patroon standaard zónder IGNORECASE, waardoor
            # "nl91abna0417164300" niet matcht. In vrije tekst van cliënten is
            # kleine letters normaal, dus die vlag gaat terug aan. De validatie
            # blijft streng: bij een match die alléén in hoofdletters een geldig
            # landformaat heeft, geeft validate_result None (neutraal) in plaats
            # van True, zodat zo'n treffer op de patroonscore blijft staan en
            # niet op 1.00 wordt vastgepind.
            regex_flags=re.DOTALL | re.MULTILINE | re.IGNORECASE,
        )
