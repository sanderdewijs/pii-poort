"""Naam-uitbreiding: de achternaam meenemen die spaCy laat liggen.

Meetaanleiding
--------------
Shadowlab, 01-08 tot 07-08-2026: 87 partial-lekken op PERSON, en in
alle 87 gevallen lekte de *achternaam*. Nooit de voornaam, nooit het
hele lek. Een greep uit de gemeten oppervlakken:

===============================  ==================
canary                           wat er bleef staan
===============================  ==================
``Ruben in 't Sterrenburg``      ``Sterrenburg``
``Femek Roelvink-Slotemaker``    ``Roelvink``, ``Slotemaker``
``Ilse Zwiersen``                ``Zwiersen``
``Femke\\nZwiersen``              ``Zwiersen``
``Ilse de Veenuhizen``           ``Veenuhizen``
===============================  ==================

Waarom positioneel en niet lexicaal
-----------------------------------
Op ``mevrouw Ilse de Veenuhizen`` geeft spaCy ``PERSON 'Ilse de'`` — het
tussenvoegsel zit er al ín, alleen het woord erna ontbreekt. De ontbrekende
stap is dus niet "herken deze achternaam" maar "neem het hoofdletterwoord
dat erachter staat mee". Dat onderscheid is de hele module waard: een
positionele regel heeft geen vocabulaire nodig en werkt daarom net zo goed
op ``Veenuhizen`` als op ``Veenhuizen``. De typo-canary's lost hij gratis
op, en de over-regels-afgebroken canary's ook, zolang de scheiding een
newline mag zijn.

Geen tweede spaCy-ronde, anders dan bij ``caps_rescan``: dit is pure
string-rekenkunde over spans die er al zijn, dus de pas kost geen latency.

Vier remmen op de precisie
--------------------------
1. **Leestekens stoppen hard.** De scheiding mag alleen witruimte zijn, dus
   ``Beste Sanne, Hartelijk dank`` stopt vanzelf op de komma. Dit is de
   belangrijkste rem en hij is gratis.
2. **Risicovolle voorzetsels eisen een lidwoord.** ``in``, ``op``, ``uit``
   en ``aan`` zijn óók gewone voorzetsels; zonder rem zou ``Ilse in Zwolle``
   de plaatsnaam meepakken. Echte Nederlandse tussenvoegsels van die vorm
   hebben altijd een lidwoord achter zich (``in 't``, ``op de``, ``aan de``),
   en die eis filtert precies het verschil.
3. **Denylist.** ``CAPS_DENYLIST`` wordt hergebruikt, niet gekopieerd, plus
   ``NAME_STOPWORDS`` voor zinsopeners, weekdagen, maanden en — dat is de
   medische rem — instellings- en zorgwoorden.
4. **Budget.** Hooguit drie hoofdletterwoorden. Een Nederlandse naam die er
   meer nodig heeft bestaat praktisch niet; wat erop lijkt is een opsomming.

De afweging is bewust asymmetrisch. Een gelekte achternaam naast een
diagnose is onomkeerbaar; een woord te veel gemaskeerd staat in de vault en
komt er met ``restore_text`` weer uit. Waar de keuze staat tussen één woord
te veel en één te weinig kiezen we te veel — behalve wanneer dat woord uit
het medische domein komt, want dan sloopt het juist de informatie waarvoor
het model wordt aangeroepen. Vandaar dat de rem vocabulaire-vormig is en
niet kansvormig: de drempel omhoog zetten zou over de hele linie recall
kosten voor een probleem dat in één woordcategorie zit.

Geaccepteerd faalgeval: ``Ilse Woensdag`` — een hoofdletterwoord dat op een
achternaam lijkt maar het niet is. ``Woensdag`` staat in de stopwoorden,
maar het patroon is principieel niet dicht te krijgen.

Naar links, alleen bij een koppeltekenachternaam
------------------------------------------------
Tot 05-12-2026 stond hier "alleen naar rechts": in de 87 lekken van augustus
viel de voornaam altijd binnen de span. Dat klopt niet meer. In
``cliënt Esmee Zwiersen-Molenkamp (BSN …)`` labelt spaCy alleen
``Zwiersen-Molenkamp`` als PERSON en blijft de voornaam staan
(``docs/samengestelde-namen-ontwerp.md`` §2.1, §4.1).

Een span die met een koppeltekenwoord begint, wordt daarom met hooguit één
woord naar links verlengd, als dat woord direct links staat (alleen spaties,
geen regeleinde of leesteken), met een hoofdletter begint, niet in de
stopwoorden staat, en in de voornamenlijst (``app/voornamen.py``) voorkomt.
Die laatste eis is de rem: zonder die eis gaan ``Cliënt``, ``Mevrouw`` of een
zinsopener mee. Alleen bij een koppeltekenstart, want dat is het enige gemeten
geval. Eigen schakelaar ``PII_NAME_EXTEND_LEFT_ENABLED`` en eigen
recognizernaam ``LEFT_RECOGNIZER_NAME``.
"""

from __future__ import annotations

import os
import re

from presidio_analyzer import RecognizerResult

from app.caps_rescan import CAPS_DENYLIST
from app.voornamen import is_voornaam

RECOGNIZER_NAME = "PersonSpanExtender"
"""Moet ook in ``_NER_RECOGNIZERS`` van ``pseudonymizer`` staan.

``_from_analyzer`` classificeert elke recognizer-naam die het niet kent als
regex-laag, en die wint van álle spaCy-spans. Een positioneel gerádén
naamspan met regex-prioriteit is stil en fout.
"""

LEFT_RECOGNIZER_NAME = "PersonSpanExtenderLeft"
"""De linkse uitbreiding apart, zodat hij te tellen is. Staat ook in
``_NER_RECOGNIZERS``."""

EXTEND_ENTITIES: tuple[str, ...] = ("PERSON",)

_U = "A-ZÀ-ÖØ-Þ"
_L = "a-zà-öø-ÿ"

SEPARATOR_RE = re.compile(r"[ \t]*\n?[ \t]*")
"""Witruimte met hooguit één regeleinde — twee lege regels is een nieuwe
alinea, geen doorlopende naam."""

TOKEN_RE = re.compile(rf"[{_U}{_L}'’]+(?:-[{_U}{_L}'’]+)*")
"""Eén woord: letters en apostrofs, koppelteken alleen tússen delen.

Punten zitten er bewust niet in. Een naam aan het eind van een zin
(``Zwiersen.``) zou anders de zinspunt meenemen, en een winnende span
wordt niet op de rand geschoond zoals een bijgesneden restant.
"""

NAME_WORD_RE = re.compile(rf"^[{_U}]")
"""Een naamwoord begint met een hoofdletter — het enige signaal dat een
achternaam van een gewoon woord scheidt zonder vocabulaire."""

LINE_MARKER_RE = re.compile(r"[-*•]|\d+[.)]")
"""Opsommingsteken aan het begin van de volgende regel: geen naam.

Geen ``^``-anker: ``Pattern.match(text, pos)`` bindt al aan ``pos``, terwijl
``^`` zonder MULTILINE alsnog alleen op tekstbegin zou matchen.
"""

ARTICLE_PARTICLES: frozenset[str] = frozenset(
    {"van", "de", "der", "den", "het", "'t", "’t", "ten", "ter", "te"}
)
"""Tussenvoegsels die op zichzelf mogen staan. Kleine letters, exact
vergeleken: een hoofdletter-``De`` aan het begin van een zin is geen
tussenvoegsel."""

PREPOSITION_PARTICLES: frozenset[str] = frozenset(
    {"in", "op", "aan", "bij", "uit", "over", "voor"}
)
"""Tussenvoegsels die alleen tellen mét een lidwoord erachter — zie rem 2."""

NAME_STOPWORDS: frozenset[str] = frozenset(
    {
        # Zinsopeners: de prijs van een newline in de scheiding.
        "daarna", "vervolgens", "toen", "ook", "verder", "dit", "dat", "deze",
        "die", "ik", "hij", "zij", "wij", "er", "als", "maar", "want", "omdat",
        "sinds", "tijdens", "volgens", "helaas", "graag", "inmiddels", "nu",
        "daarom", "echter", "hierbij", "hieronder", "bovendien", "tot", "na",
        "reden", "datum", "geboren",
        # Weekdagen en maanden.
        "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag",
        "zondag", "januari", "februari", "maart", "april", "mei", "juni",
        "juli", "augustus", "september", "oktober", "november", "december",
        # Briefwendingen die niet al in CAPS_DENYLIST staan.
        "beste", "geachte", "hartelijk", "vriendelijke", "met", "bedankt",
        "hoogachtend",
        # De medische rem: zorg- en instellingswoorden.
        "ziekenhuis", "kliniek", "apotheek", "huisarts", "specialist",
        "gemeente", "afdeling", "zorggroep", "praktijk", "polikliniek",
        "revalidatie", "umcg", "umcu", "amc", "vumc", "lumc", "erasmus",
        "isala", "radboudumc", "radboud", "mst", "zgt", "rivm", "ggd", "ggz",
        "cak", "cbr", "uwv", "svb",
    }
)
"""Hoofdletterwoorden die nooit een achternaam voortzetten.

Aanvullend op ``CAPS_DENYLIST``, niet overlappend: de briefwendingen staan
daar al en worden hier hergebruikt, zodat één toevoeging daar meteen ook
hier werkt. ``test_caps_denylist_is_reused_not_copied`` bewaakt dat.
"""

MAX_NAME_WORDS = 3
MAX_PARTICLES = 3


def name_extend_enabled() -> bool:
    """Lees ``PII_NAME_EXTEND_ENABLED`` (default aan).

    Standaard aan: de pas dicht een gat dat in productie gemeten is. De
    schakelaar is er om hem uit te kunnen zetten, niet als opt-in.
    """
    return os.environ.get("PII_NAME_EXTEND_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def name_extend_left_enabled() -> bool:
    """Lees ``PII_NAME_EXTEND_LEFT_ENABLED`` (default aan)."""
    return os.environ.get("PII_NAME_EXTEND_LEFT_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


LEFT_WORD_RE = re.compile(rf"[{_U}][{_L}'’]+[ \t]+$")
"""Een hoofdletterwoord met alleen spaties of tabs tot het spanbegin."""


def extend_left(text: str, start: int) -> int | None:
    """Nieuw beginpunt als de span op ``start`` een koppeltekenachternaam is
    met een voornaam uit de lijst er direct links van, anders ``None``."""
    token = TOKEN_RE.match(text, start)
    if token is None or "-" not in token.group(0):
        return None
    window = text[max(0, start - 40) : start]
    word = LEFT_WORD_RE.search(window)
    if word is None:
        return None
    word_start = start - len(window) + word.start()
    if word_start > 0 and (text[word_start - 1].isalnum() or text[word_start - 1] in "-'’"):
        return None  # deel van een langer woord
    candidate = word.group(0).rstrip()
    if _is_blocked(candidate) or not is_voornaam(candidate):
        return None
    return word_start


def _is_blocked(token: str) -> bool:
    folded = token.casefold()
    return folded in NAME_STOPWORDS or folded in CAPS_DENYLIST


def _is_name_word(token: str) -> bool:
    """Een woord dat een naam kan voortzetten: begint met een hoofdletter."""
    return NAME_WORD_RE.match(token) is not None


def extend_span(text: str, start: int, end: int) -> int | None:
    """Nieuw eindpunt voor de naamspan ``text[start:end]``, of ``None``.

    Levert alleen een waarde op als er minstens één hoofdletterwoord bij
    komt; een span die op een tussenvoegsel eindigt is geen naam.
    """
    cursor = end
    while cursor > start and text[cursor - 1].isspace():
        cursor -= 1  # spaCy levert soms "Ruben   " inclusief spaties

    extended_end = cursor
    names = 0
    particles = 0

    while names < MAX_NAME_WORDS and particles < MAX_PARTICLES:
        separator = SEPARATOR_RE.match(text, cursor)
        if separator is None or separator.end() == cursor:
            break  # geen witruimte: leesteken of einde tekst
        if text.count("\n", cursor, separator.end()) and LINE_MARKER_RE.match(
            text, separator.end()
        ):
            break

        token_match = TOKEN_RE.match(text, separator.end())
        if token_match is None:
            break
        token = token_match.group(0)

        if token in ARTICLE_PARTICLES:
            particles += 1
            cursor = token_match.end()
            continue

        if token in PREPOSITION_PARTICLES:
            follower = SEPARATOR_RE.match(text, token_match.end())
            next_token = (
                TOKEN_RE.match(text, follower.end()) if follower is not None else None
            )
            if next_token is None or next_token.group(0) not in ARTICLE_PARTICLES:
                break  # gewoon voorzetsel, geen tussenvoegsel
            particles += 1
            cursor = token_match.end()
            continue

        if _is_blocked(token) or not _is_name_word(token):
            break

        names += 1
        cursor = token_match.end()
        extended_end = cursor

    return extended_end if names else None


def extend_person_spans(
    text: str, results: list[RecognizerResult]
) -> list[RecognizerResult]:
    """Langere varianten van de PERSON-spans die aan een naam vastzitten.

    De uitbreidingen worden *toegevoegd*, niet vervangen: ``select_spans``
    lost de overlap toch al op en de langere span wint daar binnen dezelfde
    laag op lengte, waarna hij de kortere volledig absorbeert.
    """
    extended: list[RecognizerResult] = []
    left = name_extend_left_enabled()
    for result in results:
        if result.entity_type not in EXTEND_ENTITIES:
            continue
        new_start = extend_left(text, result.start) if left else None
        if new_start is not None:
            right = extend_span(text, result.start, result.end)
            extended.append(
                RecognizerResult(
                    entity_type=result.entity_type,
                    start=new_start,
                    end=max(result.end, right or result.end),
                    score=result.score,
                    analysis_explanation=None,
                    recognition_metadata={"recognizer_name": LEFT_RECOGNIZER_NAME},
                )
            )
        new_end = extend_span(text, result.start, result.end)
        if new_end is None or new_end <= result.end:
            continue
        extended.append(
            RecognizerResult(
                entity_type=result.entity_type,
                start=result.start,
                end=new_end,
                score=result.score,
                analysis_explanation=None,
                recognition_metadata={"recognizer_name": RECOGNIZER_NAME},
            )
        )
    return extended
