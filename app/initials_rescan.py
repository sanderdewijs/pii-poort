"""Initialen-herscan: namen als ``W.V. Williamson`` terugvinden voor spaCy.

Meetaanleiding
--------------
Shadowlab, een productiebatch: in een medisch briefhoofd bleef een
volledige naam ongeredigeerd, terwijl de geboortedatum ernaast wél wegging::

    Betreft: W.V. Williamson, geb. ##################

Een testmatrix (``tests/test_briefhoofd_namen.py``) heeft de oorzaak
uiteengelegd over zes achternamen, drie Nederlandse en drie buitenlandse:

============================  ====================
variant                       achternaam gevonden
============================  ====================
voluit in een zin             6/6
initialen in een zin          6/6
voluit in een briefhoofd      6/6
initialen ín een briefhoofd   **1/6**
============================  ====================

Twee verklaringen vielen daarmee af. Het ligt niet aan de taal — de
Nederlandse namen falen even hard als de buitenlandse — en niet aan de
initialen op zich, want in een gewone zin gaat het goed. Het is de stapeling:
``Betreft:`` levert geen zinssyntaxis, en de punten in ``W.V.`` breken de
zinssegmentatie. Samen halen ze allebei de signalen weg waar de NER-laag op
leunt. Alleen ``Fitzgerald`` overleefde, vermoedelijk op een sterke eigen
prior in het vocabulaire — wat de diagnose bevestigt in plaats van weerlegt.

Aanpak
------
Dezelfde vorm als ``caps_rescan``: de initialen krijgen in een *kopie* van de
tekst een echte voornaam van exact dezelfde lengte, waarna dezelfde analyzer
er nog een keer overheen gaat. ``W.V.`` en ``Anna`` zijn allebei vier tekens,
dus de offsets van de kopie gelden 1-op-1 voor het origineel. Alleen vondsten
die de oorspronkelijke reeks raken tellen mee.

Waarom een echte voornaam en geen willekeurige letters: de meting hierboven
laat zien dat ``Betreft: Anna Zwiersen`` wél gevonden wordt. Het gat zit in de
vorm van de initialen, niet in de kop. Een pseudo-naam die zelf buiten het
vocabulaire valt, zou het gat verplaatsen in plaats van dichten.

Precisie
--------
Drie remmen, want een enkele initiaal gevolgd door een hoofdletterwoord is
ook de vorm van een genummerde kop (``A. Voorgeschiedenis``) en van medische
afkortingen (``I.V. Toediening``):

1. ``INITIALS_DENYLIST`` — afkortingsreeksen die nooit initialen zijn.
2. ``SECTION_WORDS`` — kopwoorden die in dit corpus achter een lijstletter
   staan en geen achternaam zijn.
3. ``CAPS_DENYLIST`` uit ``caps_rescan`` — vaste briefwendingen. Hergebruikt,
   niet gekopieerd: één lijst onderhouden is het punt.
"""

from __future__ import annotations

import os
import re

from presidio_analyzer import AnalyzerEngine, RecognizerResult

from app.caps_rescan import CAPS, filter_caps_denylist

INITIAL = rf"[{CAPS}]\."
"""Eén initiaal: hoofdletter plus punt. ``Dhr.`` valt buiten deze vorm."""

TUSSEN = r"(?:(?:van|de|der|den|het|ten|ter|te|op)\s+)*"
"""Nederlandse tussenvoegsels tussen initialen en achternaam."""

SURNAME = rf"[{CAPS}][a-zà-ÿ'’-]+"
"""Achternaam: hoofdletter gevolgd door kleine letters, minstens twee tekens."""

INITIALS_RUN_RE = re.compile(rf"\b((?:{INITIAL}[ \t]*){{1,4}}){TUSSEN}({SURNAME})")
"""Groep 1 = de initialen, groep 2 = de achternaam, match = de hele reeks."""

RESCAN_ENTITIES: tuple[str, ...] = ("PERSON",)

INITIALS_DENYLIST: frozenset[str] = frozenset(
    {
        # medisch
        "iv", "im", "sc", "po", "zn", "eci", "ok", "ic", "ecg", "eeg", "mri", "ct",
        # brief- en spreektaal
        "tav", "mbt", "ivm", "nav", "dwz", "oa", "ed", "nb", "pm", "bv", "ca",
        "aub", "svp", "mvg", "dd", "ad", "vs", "cq", "ea", "ivp",
        # geografisch/organisatorisch
        "us", "uk", "eu", "nl", "nv",
    }
)
"""Afkortingsreeksen die de vorm van initialen hebben maar het niet zijn.
Vergeleken op casefold zonder punten en spaties."""

SECTION_WORDS: frozenset[str] = frozenset(
    {
        "voorgeschiedenis", "anamnese", "conclusie", "beleid", "bevindingen",
        "behandeling", "diagnose", "medicatie", "onderzoek", "verslag",
        "samenvatting", "aanleiding", "advies", "controle", "beloop",
        "lichamelijk", "aanvullend", "differentiaal", "epicrise", "status",
        "indicatie", "prognose", "afspraken", "vervolg", "bijlage", "bijlagen",
    }
)
"""Kopwoorden die achter een lijstletter staan (``A. Voorgeschiedenis``).
Zonder deze rem zou de herscan een genummerde kop tot naam promoveren."""

# Voornamen van exact deze lengte, om de initialen lengtebehoudend te
# vervangen. ``W.V.`` is vier tekens en wordt ``Anna``; ``A. J.`` is vijf en
# wordt ``Sanne``. Langer dan tien komt in de praktijk niet voor — vier
# initialen met spaties is al acht.
FIRST_NAME_BY_LENGTH: dict[int, str] = {
    2: "Jo",
    3: "Jan",
    4: "Anna",
    5: "Sanne",
    6: "Marije",
    7: "Martijn",
    8: "Karolien",
    9: "Josephine",
    10: "Wilhelmina",
}

MIN_SPAN_LENGTH = 2


def initials_rescan_enabled() -> bool:
    """Lees ``PII_INITIALS_RESCAN_ENABLED`` (default aan).

    Standaard aan, net als de hoofdletter-herscan: het gat is in productie
    geraakt. De schakelaar is er om hem uit te zetten als de extra spaCy-ronde
    te duur blijkt, niet als opt-in.
    """
    return os.environ.get("PII_INITIALS_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _initials_key(initials: str) -> str:
    """Casefold zonder punten of spaties, voor vergelijking met de denylist."""
    return re.sub(r"[^0-9A-Za-zÀ-ÿ]", "", initials).casefold()


def find_initials_runs(text: str) -> list[tuple[int, int, int, int]]:
    """Reeksen ``initialen + achternaam``.

    Levert per treffer ``(run_start, run_end, initials_start, initials_end)``.
    De initialen-grenzen zijn getrimd tot vóór de scheidende witruimte, zodat
    de vervanging alleen de initialen zelf raakt.
    """
    runs: list[tuple[int, int, int, int]] = []
    for match in INITIALS_RUN_RE.finditer(text):
        initials = match.group(1)
        surname = match.group(2)
        if _initials_key(initials) in INITIALS_DENYLIST:
            continue
        if surname.casefold() in SECTION_WORDS:
            continue
        if len(surname) < MIN_SPAN_LENGTH:
            continue
        ini_start, ini_end = match.span(1)
        while ini_end > ini_start and text[ini_end - 1] in " \t":
            ini_end -= 1
        runs.append((match.start(), match.end(), ini_start, ini_end))
    return runs


def normalize_initials(text: str, runs: list[tuple[int, int, int, int]]) -> str | None:
    """Geef ``text`` terug met elke initialenreeks vervangen door een voornaam.

    Levert ``None`` op zodra een reeks niet lengtebehoudend te vervangen is —
    dan klopt de offset-gelijkheid niet meer, en stilzwijgend doorgaan is
    gevaarlijker dan de herscan overslaan.
    """
    chars = list(text)
    for _, _, ini_start, ini_end in runs:
        width = ini_end - ini_start
        replacement = FIRST_NAME_BY_LENGTH.get(width)
        if replacement is None or len(replacement) != width:
            return None
        chars[ini_start:ini_end] = list(replacement)
    normalized = "".join(chars)
    return normalized if len(normalized) == len(text) else None


def rescan_initials(
    analyzer: AnalyzerEngine,
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """Extra PERSON-vondsten binnen reeksen van initialen plus achternaam.

    Geeft een lege lijst zodra er niets te herscannen valt, zodat de tweede
    spaCy-ronde alleen kosten maakt bij tekst die deze vorm bevat.
    """
    scoped = [e for e in RESCAN_ENTITIES if entities is None or e in entities]
    if not scoped:
        return []

    runs = find_initials_runs(text)
    if not runs:
        return []

    normalized = normalize_initials(text, runs)
    if normalized is None:
        return []

    results = analyzer.analyze(
        text=normalized,
        language="nl",
        entities=scoped,
        score_threshold=threshold,
    )
    touching = [
        r
        for r in results
        if any(r.start < run_end and r.end > run_start for run_start, run_end, _, _ in runs)
    ]
    return filter_caps_denylist(touching, text)
