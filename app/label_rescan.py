"""Labelregel-herscan: namen achter ``Verificatie door:`` en verwante labels.

Meetaanleiding: een vondst van shadowlab. In een bijlage met
zorginformatiebouwstenen bleef de naam achter ``Verificatie door:`` telkens
ongeredigeerd. spaCy ziet zo'n naam wel, maar geeft hem in een labelregel een
label dat Presidio negeert (``ORG``, ``WORK_OF_ART``, ``LANGUAGE``), of labelt
alleen de voornaam. Ontwerp en diagnose: ``docs/labelregel-namen-ontwerp.md``.

Waarom positioneel en niet herlabelen: spaCy's spans lopen in deze regels vaak
door tot in de medische regels eronder. Herlabelen naar PERSON zou die inhoud
meemaskeren. Het label kondigt een naam aan en de regel eindigt waar de naam
eindigt; dat is het enige signaal dat hier gebruikt wordt.

Contract (ontwerp §4):

1. Een label uit ``LABELS`` aan het begin van een regel, gevolgd door ``:``.
2. De waarde loopt tot regeleinde, ``,``, ``;``, ``(`` of einde tekst — nooit
   over een regeleinde heen. Daarin verschilt deze pas van ``name_extend``.
3. Een titel vooraan (``dr.``, ``mw.``) wordt overgeslagen. Daarna optionele
   initialen, dan één tot ``MAX_NAME_WORDS`` hoofdletterwoorden met
   tussenvoegsels ertussen. De span stopt bij het eerste woord dat geen deel
   van een naam kan zijn (cijfers, kleine letters).
4. Staat er in die reeks een woord uit ``NAME_STOPWORDS``, ``CAPS_DENYLIST``
   of de specialismerem, dan geen span: dan is de waarde een afdeling of
   functie, geen naam.

Additief: de pas voegt PERSON-spans toe en onderdrukt niets.
"""

from __future__ import annotations

import os
import re

from presidio_analyzer import RecognizerResult

from app.caps_rescan import CAPS_DENYLIST
from app.name_extend import (
    ARTICLE_PARTICLES,
    MAX_NAME_WORDS,
    NAME_STOPWORDS,
    NAME_WORD_RE,
    PREPOSITION_PARTICLES,
    TOKEN_RE,
)

RECOGNIZER_NAME = "LabelLineRescan"
"""Moet ook in ``_NER_RECOGNIZERS`` van ``pseudonymizer`` staan.

Een onbekende recognizer-naam wordt regex-laag, en die wint van álle
spaCy-spans. Een positioneel afgeleide naamspan hoort op NER-prioriteit.
"""

SCORE = 0.85
"""Gelijk aan de spaCy-recognizer: bij overlap binnen de NER-laag beslist dan
de lengte, zoals nu al tussen spaCy en ``name_extend``."""

LABELS: tuple[str, ...] = (
    "verificatie door",
    "uitgevoerd door",
    "vastgelegd door",
    "gecontroleerd door",
    "ondertekend door",
    "behandelend arts",
    "behandelaar",
    "aanvrager",
    "verwijzer",
    "patiënt",
    "patient",
    "cliënt",
    "client",
    "voor",
)
"""Gesloten lijst. ``verificatie door`` komt uit een productiebatch;
``uitgevoerd door`` en ``behandelaar`` zijn met twintig
verzonnen namen gemeten (ontwerp §2, 2-3/20 gemist). De overige zijn
zusterlabels uit dezelfde bouwsteenblokken, nog niet apart gemeten. Een open
patroon (``<woord> door:``) zou ook ``Veroorzaakt door: Griep`` pakken.

``patiënt``, ``cliënt`` en ``voor`` komen uit ``samengestelde-namen-ontwerp.md``
§4.3: ``Patiënt:`` uit de canary-batch van 04-12-2026, ``Voor:`` uit een
briefhoofd. Elk gemeten met twintig
verzonnen namen in ``tests/test_samengestelde_namen.py``. De spelling zonder
trema is hetzelfde label, zoals iemand het intikt."""

TITLES: frozenset[str] = frozenset(
    {"dr", "drs", "mr", "ir", "ing", "prof", "mw", "mevr", "mevrouw", "dhr", "heer"}
)
"""Titels en aanspreekvormen vooraan de waarde, zonder punt en in kleine
letters vergeleken. Ze vallen buiten de span: ``mw.`` is geen naam, en zonder
deze lijst stopt de naamvormcontrole al op het eerste woord."""

SPECIALISM_SUFFIXES: tuple[str, ...] = ("logie", "kunde", "chirurgie", "therapie")
"""Een woord met dit achtervoegsel is een vakgebied, geen naam
(``Dermatologie``, ``Cardiologie``). Bewust zonder ``arts``: dat raakt echte
achternamen (``Aarts``, ``Zwarts``, ``Gerarts``)."""

SPECIALISM_WORDS: frozenset[str] = frozenset(
    {
        "laboratorium", "spoedeisende", "poli", "interne", "intensive",
        "kinderarts", "oogarts", "tandarts", "bedrijfsarts", "verpleeghuisarts",
    }
)
"""Afdelingen en functies die de naamvorm halen en niet in ``NAME_STOPWORDS``
staan. Bewust hier en niet daar: die lijst stuurt ook ``name_extend``
(ontwerp §4, specialismerem)."""

TRIM_LABELS: tuple[str, ...] = LABELS[:9]
"""De labels waarop ``line_trim`` knipt: de negen van 03-12-2026, niet de
labels die er met ``samengestelde-namen-ontwerp.md`` §4.3 bij kwamen. De knip
is een uitzondering op "lagen zijn additief" (``regelgrens-overredactie-
ontwerp.md`` §4); haar bereik uitbreiden vraagt een eigen meting, en die is er
voor ``Patiënt:`` en ``Voor:`` niet."""

_TRIM_LABEL_ALT = "|".join(
    r"[ \t]+".join(map(re.escape, label.split())) for label in TRIM_LABELS
)

TRIM_LABEL_LINE_RE = re.compile(
    rf"^[ \t]*(?:{_TRIM_LABEL_ALT})[ \t]*:[ \t]*(?P<value>[^\n\r,;(]*)",
    re.IGNORECASE | re.MULTILINE,
)
"""``LABEL_LINE_RE`` zoals hij op 03-12-2026 was, voor ``line_trim``."""

_LABEL_ALT = "|".join(r"[ \t]+".join(map(re.escape, label.split())) for label in LABELS)

LABEL_LINE_RE = re.compile(
    rf"(?:^[ \t]*|(?<=[.!?])[ \t]+)(?:{_LABEL_ALT})[ \t]*:[ \t]*(?P<value>[^\n\r,;(]*)",
    re.IGNORECASE | re.MULTILINE,
)
"""Label aan het begin van een regel of van een zin; de waarde stopt vóór
regeleinde, ``,``, ``;`` of ``(``.

Het zinsbegin (na ``.``, ``!`` of ``?`` en witruimte) is erbij gekomen met
``samengestelde-namen-ontwerp.md`` §4.3: het canarysjabloon
``mangled_initialen_met_geboortedatum`` heeft ``… problematiek. Patiënt:
R.T. in 't Molenkamp``. Midden in een zin blijft een label geen label
(``bedankt voor: …``)."""

_U = "A-ZÀ-ÖØ-Þ"
INITIALS_RE = re.compile(rf"(?:[{_U}]\.){{1,4}}")
"""``J.`` of ``J.P.M.`` — alleen vóór het eerste naamwoord."""

TITLE_RE = re.compile(r"([A-Za-z]+)\.?")


SALUTATION_RECOGNIZER_NAME = "SalutationRescan"
"""Eigen naam voor de aanspreekvormpas, zodat hij apart te tellen en uit te
zetten is. Staat net als ``RECOGNIZER_NAME`` in ``_NER_RECOGNIZERS``."""

SALUTATION_RE = re.compile(
    r"(?<![\w.])(?:mevrouw|mevr\.?|mw\.?|dhr\.?|de[ \t]+heer|meneer)"
    r"[ \t]+(?P<value>[^\n\r,;(]*)",
    re.IGNORECASE,
)
"""Aanspreekvorm met de rest van de regel tot ``,``, ``;`` of ``(``.

Meetaanleiding: een briefhoofd (``samengestelde-namen-ontwerp.md`` §2.4).
De nagebouwde vorm ``Mevrouw HMT VEENHUIZEN, Huisarts`` lekt: ``initials_rescan`` kent alleen initialen mét punten, en
``caps_rescan`` maakt van deze vorm ``ORG``. Daarom positioneel."""

DOTLESS_INITIALS_RE = re.compile(rf"[{_U}]{{1,4}}")
"""``HMT`` — hooguit vier hoofdletters zonder punten, direct na de
aanspreekvorm. Telt alleen mee als er een naamwoord op volgt."""


def salutation_rescan_enabled() -> bool:
    """Lees ``PII_SALUTATION_RESCAN_ENABLED`` (default aan)."""
    return os.environ.get("PII_SALUTATION_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def salutation_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    """De naamspan in ``text[start:end]`` direct na een aanspreekvorm.

    Initialen zonder punten vooraan worden meegenomen als er een naamwoord op
    volgt; daarna dezelfde naamvormeis als achter een label. ``Mevrouw ABC``
    zonder naamwoord levert niets op: drie hoofdletters alleen zijn geen naam
    (en losse initialen zijn geen lek, besluit 05-12-2026).
    """
    words = [(start + m.start(), start + m.end()) for m in re.finditer(r"\S+", text[start:end])]
    if not words:
        return None
    initials_start: int | None = None
    if len(words) > 1 and DOTLESS_INITIALS_RE.fullmatch(text, *words[0]):
        initials_start = words[0][0]
        start = words[1][0]
    span = name_span(text, start, end)
    if span is None or DOTLESS_INITIALS_RE.fullmatch(text, *span):
        return None
    if initials_start is not None and span[0] == start:
        return initials_start, span[1]
    return span


def rescan_salutations(
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """PERSON-spans voor een naam direct achter ``Mevrouw``, ``Dhr.`` enz."""
    if entities is not None and "PERSON" not in entities:
        return []
    if threshold > SCORE:
        return []

    found: list[RecognizerResult] = []
    for match in SALUTATION_RE.finditer(text):
        span = salutation_span(text, match.start("value"), match.end("value"))
        if span is None:
            continue
        found.append(
            RecognizerResult(
                entity_type="PERSON",
                start=span[0],
                end=span[1],
                score=SCORE,
                analysis_explanation=None,
                recognition_metadata={"recognizer_name": SALUTATION_RECOGNIZER_NAME},
            )
        )
    return found


def label_rescan_enabled() -> bool:
    """Lees ``PII_LABEL_RESCAN_ENABLED`` (default aan).

    Standaard aan: de pas dicht een gat dat in productie gemeten is. De
    schakelaar is er om hem uit te kunnen zetten, niet als opt-in.
    """
    return os.environ.get("PII_LABEL_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _is_blocked(word: str) -> bool:
    folded = word.casefold()
    if folded in NAME_STOPWORDS or folded in CAPS_DENYLIST or folded in SPECIALISM_WORDS:
        return True
    if folded.endswith(SPECIALISM_SUFFIXES):
        return True
    # Samenstellingen met koppeltekens die op ``arts`` eindigen
    # (``Maag-darm-leverarts``); een kale ``-arts`` is vaak een achternaam.
    return "-" in folded and folded.endswith("arts")


def _as_particle(word: str) -> str:
    """``word`` zoals het met de tussenvoegsellijsten vergeleken wordt."""
    return word.lower() if word.isupper() else word


def name_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    """De naamspan binnen de labelwaarde ``text[start:end]``, of ``None``."""
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", text[start:end])]
    words = [(start + s, start + e) for s, e in words]

    i = 0
    while i < len(words):  # titels vooraan overslaan
        title = TITLE_RE.fullmatch(text, *words[i])
        if title is None:
            break
        folded = title.group(1).casefold()
        is_de_heer = (
            folded == "de"
            and i + 1 < len(words)
            and text[words[i + 1][0] : words[i + 1][1]].casefold() == "heer"
        )
        if folded not in TITLES and not is_de_heer:
            break
        i += 1

    span_start: int | None = None
    span_end: int | None = None
    names = 0
    while i < len(words) and names < MAX_NAME_WORDS:
        w_start, w_end = words[i]
        word = text[w_start:w_end]

        if names == 0 and INITIALS_RE.fullmatch(word):
            span_start = w_start if span_start is None else span_start
            i += 1
            continue

        # Een tussenvoegsel in kapitalen (``VAN DER``, ``IN 'T``) is er ook een:
        # in een naam als ``HMT IN 'T OTTENHOF`` is dat ondubbelzinnig. Een
        # ``De`` met alleen een hoofdletter vooraan blijft een naamwoord.
        particle = _as_particle(word)
        if particle in ARTICLE_PARTICLES and span_start is not None:
            i += 1
            continue
        if particle in PREPOSITION_PARTICLES and span_start is not None:
            following = text[words[i + 1][0] : words[i + 1][1]] if i + 1 < len(words) else ""
            if _as_particle(following) in ARTICLE_PARTICLES:
                i += 1
                continue
            break

        token = TOKEN_RE.match(word)
        rest = word[token.end() :] if token else word
        if token is None or rest not in ("", ".") or NAME_WORD_RE.match(word) is None:
            break  # geen naamwoord: hier houdt de naam op
        if _is_blocked(token.group(0)):
            return None  # afdeling, functie of briefwending: geen naam

        span_start = w_start if span_start is None else span_start
        span_end = w_start + token.end()
        names += 1
        i += 1
        if rest:
            break  # een punt sluit de naam af

    if names == 0 or span_start is None or span_end is None:
        return None
    return span_start, span_end


def rescan_labels(
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """PERSON-spans voor namen achter een label uit ``LABELS``."""
    if entities is not None and "PERSON" not in entities:
        return []
    if threshold > SCORE:
        return []

    found: list[RecognizerResult] = []
    for match in LABEL_LINE_RE.finditer(text):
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
