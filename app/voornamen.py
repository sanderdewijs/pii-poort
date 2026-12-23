"""De voornamenlijst voor de linkse uitbreiding en de kleineletterherscan.

Gegenereerd door ``scripts/voornamen_verversen.py`` uit Wikidata, met de OpenTaal-woordenlijst als
rem (``docs/samengestelde-namen-ontwerp.md`` §9). Eén naam per regel, kleine letters.

De lijst bepaalt alleen wáár een pas kijkt, niet waar een naam eindigt. Hij komt bewust niet uit
``shadowlab/canary/values.py``: dan zou de canary zijn eigen vocabulaire meten (§4.4, rem 2).

Ontbreekt het bestand, dan meldt de lader dat luid en geeft hij een lege verzameling. De passes die
hem gebruiken dragen dan niets bij; ze redigeren nooit minder dan zonder hen (fail open).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

VOORNAMEN_PATH = Path(__file__).resolve().parent / "resources" / "voornamen.txt"


@lru_cache(maxsize=1)
def voornamen() -> frozenset[str]:
    try:
        text = VOORNAMEN_PATH.read_text(encoding="utf-8")
    except OSError:
        logger.error(
            "voornamenlijst ontbreekt (%s): linkse uitbreiding en kleineletterherscan staan "
            "feitelijk uit. Draai scripts/voornamen_verversen.py.",
            VOORNAMEN_PATH,
        )
        return frozenset()
    return frozenset(line.strip() for line in text.splitlines() if line.strip())


def is_voornaam(word: str) -> bool:
    return word.casefold() in voornamen()


WOORD_FACTOR = 12
"""Wanneer een woord in kleine letters gangbaar is (``is_gangbaar_woord``).

De vectortabel van ``nl_core_news_lg`` is op frequentie gesorteerd en hoofdlettergevoelig: de rij
is de frequentierang. Een woord is gangbaar als zijn kleine vorm minder dan ``WOORD_FACTOR`` keer
zo zeldzaam is als de vorm met hoofdletter. Gemeten op 05-12-2026 (rang klein / rang
Hoofdletter): ``ben`` 0,2, ``roos`` 1,0, ``bas`` 1,7, ``merel`` 2,6, ``mark`` 7,7, ``jan`` 10,3
(``3 jan 2024``) zijn woorden; ``koen`` 16,8, ``maarten`` 19,9 en ``dirk`` 23,9 zijn namen.

Twee afnemers: ``scripts/voornamen_verversen.py`` haalt er voornamen mee uit de lijst (§9.2), en
``lower_rescan`` sluit er een kandidaatreeks mee af (``sanne heeft koorts``: ``heeft`` is geen
achternaam)."""


def is_gangbaar_woord(word: str, vocab, factor: float = WOORD_FACTOR) -> bool:
    """Is ``word`` (kleine letters) in tekst gangbaar als gewoon woord?

    Waar: de kleine vorm heeft een frequentierang onder ``factor`` keer die van
    de vorm met hoofdletter. Een lagere ``factor`` is een strengere eis.
    """
    rows, strings = vocab.vectors.key2row, vocab.strings
    klein = rows.get(strings.add(word))
    if klein is None:
        return False  # komt in het corpus niet voor: geen gangbaar woord
    groot = rows.get(strings.add(word[:1].upper() + word[1:]))
    return groot is None or klein < factor * groot
