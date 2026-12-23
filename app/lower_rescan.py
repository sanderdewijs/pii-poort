"""Kleineletterherscan: namen in kleine letters terugvinden voor spaCy.

Het spiegelbeeld van ``caps_rescan``. Meetaanleiding: canary-batch van 04-12-2026, acht
kleingeschreven namen (``sanne sterrenburg``, ``koen op de ottenhof``) waarvan spaCy alleen de
voornaam of niets vond. Met hoofdletters gaan alle acht in dezelfde zinnen heel weg
(``docs/samengestelde-namen-ontwerp.md`` §2.2, §2.3, §4.4).

Aanpak: kandidaatreeksen krijgen in een *kopie* van de tekst hoofdletters, waarna dezelfde analyzer
er nog een keer overheen gaat. ``str.title()`` op een woord verandert de lengte niet, dus offsets
gelden 1-op-1. Alleen PERSON-vondsten die een reeks raken tellen, bijgesneden tot die reeks.

Waar gekeken wordt: een reeks begint met een kleingeschreven woord uit de voornamenlijst
(``app/voornamen.py``), gevolgd door tussenvoegsels (met de lidwoordeis van ``name_extend`` voor
``in``, ``op`` enz.) en hooguit ``MAX_WORDS`` woorden, op één regel, tot het eerste leesteken. De
lijst bepaalt alleen wáár de herscan kijkt; spaCy bepaalt waar de naam eindigt.

Een reeks stopt ook op het eerste woord dat in kleine letters veel gangbaarder is dan met een
hoofdletter (``heeft``, ``koorts``; ``STOP_FACTOR``). Zonder die rem werd ``sanne heeft koorts`` in
de kopie ``Sanne Heeft Koorts``, en dat las spaCy als één naam.

Remmen (§4.4):

1. Voornamen die ook een gewoon woord zijn staan niet in de lijst (OpenTaal-rem in
   ``scripts/voornamen_verversen.py``).
2. De lijst komt uit Wikidata, niet uit ``shadowlab/canary/values.py``. Guardtest: deze module
   importeert ``values.py`` niet.
3. Alleen PERSON uit de tweede ronde.
4. Geen tweede ronde zonder kandidaat.

De naam-uitbreiding draait binnen deze pas over de kopie: spaCy vindt in ``Koen op de Ottenhof``
alleen ``Koen``, en de uitbreiding in de pijplijn ziet in kleine letters geen naamwoord. Daarna
wordt bijgesneden tot de reeks, dus de uitbreiding kan niet buiten de kandidaat lopen.

Additief: de pas voegt PERSON-spans toe en onderdrukt niets.
"""

from __future__ import annotations

import logging
import os
import re

from presidio_analyzer import AnalyzerEngine, RecognizerResult

from app.name_extend import ARTICLE_PARTICLES, PREPOSITION_PARTICLES, extend_span
from app.voornamen import is_gangbaar_woord, voornamen

logger = logging.getLogger(__name__)

RECOGNIZER_NAME = "LowerRescan"
"""Moet ook in ``_NER_RECOGNIZERS`` van ``pseudonymizer`` staan."""

MAX_WORDS = 2
"""Woorden na de voornaam, tussenvoegsels niet meegeteld (§4.4)."""

MAX_PARTICLES = 3

STOP_FACTOR = 0.25
"""Een woord sluit de reeks af als zijn kleine vorm minstens vier keer zo vaak
voorkomt als de vorm met hoofdletter (``is_gangbaar_woord`` met deze factor).

Gemeten op 05-12-2026 (rang klein / rang Hoofdletter): werkwoorden en
zorgwoorden liggen eronder (``heeft`` 0,04, ``zegt`` 0,02, ``koorts`` 0,13,
``bloeddruk`` 0,06, ``normaal`` 0,24), achternamen die ook een woord zijn
meestal erboven (``jong`` 0,52, ``kamp`` 0,48, ``bakker`` 1,5, ``kuipers``
11). De ruimere ``WOORD_FACTOR`` van de lijst stopte ook die achternamen: 5 van
20 uitgehouden namen lekten.

Uitzonderingen met een lage verhouding zijn ``groot`` (0,08) en ``hoek`` (0,22),
en die staan als achternaam vrijwel altijd achter een lidwoord (``de groot``).
Daarom geldt de rem niet direct achter een lidwoord-tussenvoegsel. Achter een
voorzetsel met lidwoord (``in de``, ``op de``) geldt hij wel: ``sanne in de
tuin`` is geen naam."""

_L = "a-zà-öø-ÿ"
WORD_RE = re.compile(rf"(?<![\w'’-])[{_L}'’]+(?:-[{_L}'’]+)*(?![\w'’-])")
"""Een woord in kleine letters, met koppeltekens tússen delen."""

GAP_RE = re.compile(r"[ \t]+")


def lower_rescan_enabled() -> bool:
    """Lees ``PII_LOWER_RESCAN_ENABLED`` (default aan)."""
    return os.environ.get("PII_LOWER_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _next_word(text: str, pos: int) -> re.Match[str] | None:
    gap = GAP_RE.match(text, pos)
    if gap is None:
        return None
    word = WORD_RE.match(text, gap.end())
    return word


def find_candidates(text: str, vocab=None) -> list[tuple[int, int, list[tuple[int, int]]]]:
    """Kandidaatreeksen: ``(start, eind, woorden die een hoofdletter krijgen)``.

    Met ``vocab`` stopt een reeks op het eerste woord dat in kleine letters
    gangbaar is (``is_gangbaar_woord``). Zonder die rem werd ``sanne heeft
    koorts`` in de kopie ``Sanne Heeft Koorts``, en dat nam spaCy als één naam.
    """
    names = voornamen()
    if not names:
        return []
    found: list[tuple[int, int, list[tuple[int, int]]]] = []
    pos = 0
    while (first := WORD_RE.search(text, pos)) is not None:
        pos = first.end()
        if first.group(0) not in names:
            continue
        capitalize = [(first.start(), first.end())]
        end = first.end()
        words = particles = 0
        after_article = False
        cursor = first.end()
        while words < MAX_WORDS and particles <= MAX_PARTICLES:
            word = _next_word(text, cursor)
            if word is None:
                break
            token = word.group(0)
            if token in ARTICLE_PARTICLES:
                particles += 1
                cursor = word.end()
                after_article = after_article or particles == 1
                continue
            if token in PREPOSITION_PARTICLES:
                follower = _next_word(text, word.end())
                if follower is None or follower.group(0) not in ARTICLE_PARTICLES:
                    break
                particles += 1
                cursor = word.end()
                after_article = False  # ``in de``: de rem blijft gelden
                continue
            if (
                vocab is not None
                and not after_article
                and is_gangbaar_woord(token, vocab, STOP_FACTOR)
            ):
                break  # een gewoon woord: hier houdt de naam op
            after_article = False
            capitalize.append((word.start(), word.end()))
            words += 1
            cursor = end = word.end()
        found.append((first.start(), end, capitalize))
        pos = end
    return found


def capitalized_copy(text: str, words: list[tuple[int, int]]) -> str | None:
    """``text`` met hoofdletters op ``words``; ``None`` als de lengte verandert."""
    chars = list(text)
    for start, end in words:
        chars[start:end] = list(text[start:end].title())
    copy = "".join(chars)
    return copy if len(copy) == len(text) else None


def rescan_lowercase(
    analyzer: AnalyzerEngine,
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """PERSON-spans voor kleingeschreven namen die met een bekende voornaam beginnen."""
    if entities is not None and "PERSON" not in entities:
        return []
    try:
        vocab = analyzer.nlp_engine.nlp["nl"].vocab
    except (AttributeError, KeyError, TypeError):
        # Zonder vocab geen rem op ``sanne heeft koorts``: dan liever niets
        # bijdragen dan over-redigeren. Luid, want in productie hoort dit niet.
        logger.warning("lower_rescan: geen spaCy-vocab op de analyzer; pas overgeslagen")
        return []
    candidates = find_candidates(text, vocab)
    if not candidates:
        return []
    copy = capitalized_copy(text, [w for _, _, words in candidates for w in words])
    if copy is None:
        return []

    found: list[RecognizerResult] = []
    for result in analyzer.analyze(
        text=copy, language="nl", entities=["PERSON"], score_threshold=threshold
    ):
        # De naam-uitbreiding op de kopie, niet op het origineel: in kleine
        # letters ziet ze geen naamwoord. spaCy vindt in ``Koen op de Ottenhof``
        # alleen ``Koen``; in de pijplijn met hoofdletters verlengt name_extend
        # dat, en dat moet hier ook gebeuren.
        result_end = extend_span(copy, result.start, result.end) or result.end
        for start, end, _ in candidates:
            lo, hi = max(result.start, start), min(result_end, end)
            while hi > lo and not text[hi - 1].isalnum():
                hi -= 1
            if hi <= lo:
                continue
            found.append(
                RecognizerResult(
                    entity_type="PERSON",
                    start=lo,
                    end=hi,
                    score=result.score,
                    analysis_explanation=None,
                    recognition_metadata={"recognizer_name": RECOGNIZER_NAME},
                )
            )
    return found
