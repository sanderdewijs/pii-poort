"""Relatiewoordfilter voor GLiNER-vermoedens in ``/v1/verify``.

Ontwerp: ``docs/verify-relatiewoord-filter-ontwerp.md``. GLiNER slaat in
cliënttekst aan op "mijn man" en "onze zoon". ``GLINER_DENYLIST`` kent die
woorden al, maar vergelijkt de hele span exact: een kale ``man`` valt weg,
``mijn man`` niet.

Dit filter laat een vermoeden alleen vallen als alle regels uit §4 gelden:

- R1: het type is PERSON;
- R2: de span bestaat uit níets anders dan een relatiewoord, eventueel met
  één voornaamwoord of lidwoord ervoor, of ``<relatiewoord> van mij/ons/hem/haar``;
- R3: wat erna komt is aantoonbaar geen naam: een leesteken, cijfer, masker,
  regeleinde, of een kleingeschreven woord dat geen voornaam is en in kleine
  letters gangbaar is (``is_gangbaar_woord`` met de ``STOP_FACTOR`` van
  ``lower_rescan``).

Zonder spaCy-vocab of voornamenlijst valt er niets weg: zonder hulpmiddelen
moet de poort terugvallen op méér vermoedens, niet op minder.

``RX_RELATIE`` in ``scripts/shadowlab_inspect_misses.py`` stelt de omgekeerde
vraag ("staat er een relatiewoord ín?") en verborg daarmee ooit een echt lek
(``UNSAFE_FILTER_CATEGORIES`` in ``shadowlab/review.py``). Niet hergebruiken.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.lower_rescan import STOP_FACTOR
from app.voornamen import is_gangbaar_woord, voornamen

RELATION_TERMS: frozenset[str] = frozenset(
    {
        "man",
        "vrouw",
        "partner",
        "moeder",
        "vader",
        "zoon",
        "dochter",
        "zus",
        "broer",
        "kind",
        "kinderen",
    }
)
"""Familietermen; een deelverzameling van ``GLINER_DENYLIST`` (R4, met guardtest).

Een nieuw woord komt eerst in de denylist, met reden, en pas daarna hier."""

RELATION_DETERMINERS: frozenset[str] = frozenset(
    {"mijn", "m'n", "onze", "zijn", "z'n", "haar", "de", "een", "uw", "jouw", "hun"}
)
RELATION_OBJECTS: frozenset[str] = frozenset({"mij", "ons", "hem", "haar"})

_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
_FORBIDDEN = re.compile(r"[#\d]")


def is_relation_only(span: str) -> bool:
    """R2: bestaat de span uit niets anders dan een relatiewoord (met één voorwoord)?"""
    if not span or not span.strip() or _FORBIDDEN.search(span):
        return False
    # Alleen woorden en witruimte: een komma, haakje of streepje erin is al iets anders.
    if _WORD.sub("", span).strip():
        return False
    words = [w.casefold() for w in _WORD.findall(span)]
    if len(words) == 1:
        return words[0] in RELATION_TERMS
    if len(words) == 2:
        return words[0] in RELATION_DETERMINERS and words[1] in RELATION_TERMS
    if len(words) == 3:
        return (
            words[0] in RELATION_TERMS and words[1] == "van" and words[2] in RELATION_OBJECTS
        )
    return False


def neighbour_is_plain(
    text: str, end: int, vocab: Any, names: frozenset[str] | None = None
) -> bool:
    """R3: is wat ná ``end`` staat aantoonbaar geen naam?

    Spaties en één komma worden overgeslagen. Een hoofdletterwoord telt nooit
    als gewoon: direct achter de span staat het niet aan een zinsbegin.
    """
    names = voornamen() if names is None else names
    if vocab is None or not names:
        return False
    i = end
    n = len(text)
    while i < n and text[i] in " \t":
        i += 1
    if i < n and text[i] == ",":
        i += 1
        while i < n and text[i] in " \t":
            i += 1
    if i >= n or text[i] in "\r\n":
        return True
    match = _WORD.match(text, i)
    if match is None:
        return True  # leesteken, haakje, cijfer of masker
    word = match.group(0)
    if word[:1].isupper():
        return False
    if word.casefold() in names:
        return False
    return is_gangbaar_woord(word, vocab, STOP_FACTOR)


def is_relation_suspicion(
    text: str,
    start: int,
    end: int,
    entity_type: str,
    vocab: Any,
    names: frozenset[str] | None = None,
) -> bool:
    """R1 + R2 + R3: mag dit vermoeden vervallen?"""
    if entity_type != "PERSON":
        return False
    if not is_relation_only(text[start:end]):
        return False
    return neighbour_is_plain(text, end, vocab, names)


def filter_relation_suspicions[F](
    text: str, findings: Sequence[F], vocab: Any
) -> tuple[list[F], int]:
    """Laat relatiewoordvermoedens vallen; geef de rest en het aantal weggevallen terug."""
    kept: list[F] = []
    dropped = 0
    for f in findings:
        if is_relation_suspicion(text, f.start, f.end, f.type, vocab):  # type: ignore[attr-defined]
            dropped += 1
        else:
            kept.append(f)
    return kept, dropped
