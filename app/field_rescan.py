"""Veldherscan: namen als waarde van een JSON- of logfmt-veld.

Meetaanleiding: shadowlab, canary-batch van 04-12-2026. In ``"client":
"Casper Kastermans-Slotemaker"`` en ``client="Esmee Zwiersen-Molenkamp"``
labelt spaCy de naam als ``WORK_OF_ART``, ``LANGUAGE`` of ``GPE``, of helemaal
niet: ``client="Esmee de Vries"`` levert in logfmt níets op, ook met een
eenvoudige naam. Ontwerp en diagnose: ``docs/samengestelde-namen-ontwerp.md``
§2.1 en §4.2.

Positioneel, zoals ``label_rescan``: de sleutel kondigt een naam aan, de
aanhalingstekens begrenzen hem. Er wordt niets herlabeld (§3).

Contract (§4.2):

1. Twee vormen: JSON ``"<sleutel>": "<waarde>"`` en logfmt
   ``<sleutel>="<waarde>"``.
2. ``<sleutel>`` uit de gesloten lijst ``FIELD_KEYS``. Een open patroon pakt
   ook ``"author": "sys"``.
3. Binnen de waarde dezelfde naamvormeis als achter een label
   (``label_rescan.name_span``): titels overslaan, initialen, één tot drie
   hoofdletterwoorden met tussenvoegsels, geen geblokkeerd woord.
4. De span loopt nooit over het afsluitende aanhalingsteken heen.

Additief: de pas voegt PERSON-spans toe en onderdrukt niets.
"""

from __future__ import annotations

import os
import re

from presidio_analyzer import RecognizerResult

from app.label_rescan import name_span

RECOGNIZER_NAME = "FieldRescan"
"""Moet ook in ``_NER_RECOGNIZERS`` van ``pseudonymizer`` staan: een onbekende
recognizernaam wordt regexlaag en wint dan van alle spaCy-spans."""

SCORE = 0.85
"""Gelijk aan de spaCy-recognizer en ``label_rescan`` (ontwerp §8.3)."""

FIELD_KEYS: tuple[str, ...] = (
    "client",
    "cliënt",
    "klant",
    "naam",
    "name",
    "patient",
    "patiënt",
    "getuige",
    "gemachtigde",
    "wederpartij",
    "contactpersoon",
    "behandelaar",
)
"""Gesloten lijst (ontwerp §4.2, §8.4). Groeit alleen via de reviewwachtrij."""

_KEY_ALT = "|".join(map(re.escape, FIELD_KEYS))

# De waarde zonder escapes: een naam met ``\\"`` erin is geen naam.
JSON_FIELD_RE = re.compile(
    rf'"(?:{_KEY_ALT})"[ \t]*:[ \t]*"(?P<value>[^"\\\n\r]*)"',
    re.IGNORECASE,
)
LOGFMT_FIELD_RE = re.compile(
    rf'(?<![\w"])(?:{_KEY_ALT})="(?P<value>[^"\\\n\r]*)"',
    re.IGNORECASE,
)


def field_rescan_enabled() -> bool:
    """Lees ``PII_FIELD_RESCAN_ENABLED`` (default aan), zoals ``name_extend``."""
    return os.environ.get("PII_FIELD_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def rescan_fields(
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """PERSON-spans voor namen als waarde van een veld uit ``FIELD_KEYS``."""
    if entities is not None and "PERSON" not in entities:
        return []
    if threshold > SCORE:
        return []

    found: list[RecognizerResult] = []
    for pattern in (JSON_FIELD_RE, LOGFMT_FIELD_RE):
        for match in pattern.finditer(text):
            span = name_span(text, match.start("value"), match.end("value"))
            if span is None:
                continue
            found.append(
                RecognizerResult(
                    entity_type="PERSON",
                    start=span[0],
                    end=span[1],
                    score=SCORE,
                    analysis_explanation=None,
                    recognition_metadata={"recognizer_name": RECOGNIZER_NAME},
                )
            )
    return found
