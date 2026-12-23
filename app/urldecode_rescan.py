"""URL-herscan: namen terugvinden die als querystring geschreven staan.

Meetaanleiding
--------------
Shadowlab, 01-08 tot 07-08-2026: van de volledig gemiste PERSON-canary's
kwam het leeuwendeel uit één template, ``embedded_url``. Een naam die door
een querystring reist ziet er zo uit::

    GET /clienten?name=Yvonne%20van%20Wildeboer&pagina=2 200 34ms

spaCy ziet daar geen naam: ``Yvonne%20van%20Wildeboer`` is één token
zonder spaties, en de NER leunt juist op woordgrenzen. De naam-uitbreiding
helpt niet, want die stopt op de ``%``.

Lengte-behoudend, net als de kapitaal-herscan
---------------------------------------------
Percent-decoderen zou de tekst korter maken -- ``%20`` is drie tekens en
een spatie is er één -- en dan moet elke offset erna hermapt worden, met
een vault die een waarde opslaat die nergens in de brontekst staat. In
plaats daarvan wordt elke escape vervángen door iets van dezelfde lengte
dat op dezelfde plek hetzelfde doet::

    %20  ->  "   "     drie spaties: een woordgrens waar er een hoort
    %27  ->  "  '"     apostrof achteraan, zodat 't aan elkaar blijft
    %2E  ->  ".  "     punt vooraan, want die hoort bij het woord ervóór
    %2C  ->  ",  "
    %40  ->  " @ "
    +    ->  " "       alleen tussen twee letters

De offsets van de kopie gelden daardoor 1-op-1 voor het origineel, precies
zoals bij ``normalize_caps``, en de vault bewaart de originele
geëncodeerde tekst zodat ``restore_text`` hem byte-voor-byte teruggeeft.
Verandert de lengte tóch, dan wordt de herscan overgeslagen -- stilzwijgend
doorgaan met verschoven offsets is gevaarlijker dan een gemiste ronde.

Alleen PERSON
-------------
``%40`` is in ``nl_email`` al op de órigínele tekst opgelost. Zou deze
herscan ook e-mailadressen mogen claimen, dan gaat hij op de gedecodeerde
kopie over de ``&``-grens heen en levert hij een te lange span op. De
kapitaal-herscan heeft dezelfde beperking om dezelfde reden.

De naam-uitbreiding draait binnen deze pas
------------------------------------------
Op de kopie geeft spaCy ``PERSON 'Yvonne'``; pas de uitbreiding maakt daar
``'Yvonne   van   Wildeboer'`` van. Op het origineel zou diezelfde
uitbreiding op de ``%`` stoppen. De uitbreiding moet dus hier gebeuren,
op de kopie, waarna het resultaat door de gelijke offsets meteen geldig is
voor het origineel.
"""

from __future__ import annotations

import os
import re

from presidio_analyzer import AnalyzerEngine, RecognizerResult

from app.name_extend import extend_span

RECOGNIZER_NAME = "UrlDecodeRescan"
"""Moet ook in ``_NER_RECOGNIZERS`` van ``pseudonymizer`` staan — zelfde
reden als bij ``PersonSpanExtender``: een onbekende naam krijgt anders
regex-prioriteit."""

RESCAN_ENTITIES: tuple[str, ...] = ("PERSON",)

REPLACEMENTS: dict[str, str] = {
    "%20": "   ",
    "%27": "  '",
    "%2E": ".  ",
    "%2C": ",  ",
    "%40": " @ ",
}
"""Escape → even lange vervanging. Zie de moduledocstring voor de
plaatsing van het leesteken binnen de drie tekens."""

ESCAPE_RE = re.compile(
    "|".join(re.escape(escape) for escape in REPLACEMENTS), re.IGNORECASE
)

PLUS_BETWEEN_LETTERS_RE = re.compile(r"(?<=[A-Za-zÀ-ÖØ-öø-ÿ])\+(?=[A-Za-zÀ-ÖØ-öø-ÿ])")
"""``Kees+Storm`` — de andere manier waarop een spatie een URL in gaat."""


def urldecode_rescan_enabled() -> bool:
    """Lees ``PII_URLDECODE_RESCAN_ENABLED`` (default aan).

    Standaard aan: de herscan dicht een gat dat in productie gemeten is.
    De schakelaar is er om hem uit te kunnen zetten, niet als opt-in.
    """
    return os.environ.get("PII_URLDECODE_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def find_encoded_runs(text: str) -> list[tuple[int, int]]:
    """Posities van de escapes die we vervangen.

    Leeg betekent: niets te herscannen, en dan kost de pas niets.
    """
    runs = [(m.start(), m.end()) for m in ESCAPE_RE.finditer(text)]
    runs.extend((m.start(), m.end()) for m in PLUS_BETWEEN_LETTERS_RE.finditer(text))
    return sorted(runs)


def normalize_encoded(text: str) -> str | None:
    """``text`` met elke escape vervangen door een even lang equivalent.

    Levert ``None`` op als de lengte tóch verandert; zie moduledocstring.
    """
    normalized = ESCAPE_RE.sub(lambda m: REPLACEMENTS[m.group(0).upper()], text)
    normalized = PLUS_BETWEEN_LETTERS_RE.sub(" ", normalized)
    return normalized if len(normalized) == len(text) else None


def rescan_urlencoded(
    analyzer: AnalyzerEngine,
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """Extra PERSON-vondsten binnen percent-geëncodeerde tekst."""
    scoped = [e for e in RESCAN_ENTITIES if entities is None or e in entities]
    if not scoped:
        return []

    runs = find_encoded_runs(text)
    if not runs:
        return []

    normalized = normalize_encoded(text)
    if normalized is None:
        return []

    found: list[RecognizerResult] = []
    for result in analyzer.analyze(
        text=normalized,
        language="nl",
        entities=scoped,
        score_threshold=threshold,
    ):
        # De uitbreiding hoort hier, op de kopie: op het origineel loopt
        # hij op de eerste '%' vast.
        end = extend_span(normalized, result.start, result.end) or result.end
        if not any(result.start < run_end and end > run_start for run_start, run_end in runs):
            continue  # raakt geen escape: duplicaat van de eerste ronde
        found.append(
            RecognizerResult(
                entity_type=result.entity_type,
                start=result.start,
                end=end,
                score=result.score,
                analysis_explanation=None,
                recognition_metadata={"recognizer_name": RECOGNIZER_NAME},
            )
        )
    return found
