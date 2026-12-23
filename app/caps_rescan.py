"""Hoofdletter-herscan: namen in kapitalen terugvinden voor spaCy.

spaCy's ``nl_core_news_lg`` NER leunt zwaar op kapitalisatie als kenmerk.
Staat een naam volledig in hoofdletters — gebruikelijk in aanhefregels
("T.A.V. MEVROUW JANSEN"), doorgestuurde e-mail-headers en formulierkoppen —
dan valt de herkenning weg. Een probe over tien synthetische achternamen:

===========================  ====================
variant                      achternaam gevonden
===========================  ====================
rolwoord + normaal           9/10
rolwoord + HOOFDLETTERS      6/10
kale naam normaal            10/10
kale naam HOOFDLETTERS       **0/10**
===========================  ====================

De blinde vlek is dus niet gradueel maar volledig, en welke naam er doorheen
glipt hangt af van het spaCy-vocabulaire — twee namen in exact dezelfde zin
kunnen verschillend uitpakken. Dat maakt het een structureel gat, geen
incident, en het werd in productie ook echt geraakt (shadowlab:
een achternaam achter "DE HEER" bleef onberoerd).

Aanpak: kapitaalreeksen krijgen in een *kopie* van de tekst normale
kapitalisatie, waarna dezelfde analyzer daar nog een keer overheen gaat.
``str.title()`` verandert de lengte niet, dus de offsets van de kopie gelden
1-op-1 voor het origineel en er hoeft niets teruggerekend te worden. Alleen
vondsten die een kapitaalreeks raken tellen mee; de rest is een duplicaat van
de eerste ronde.

Precisie: de herscan bekijkt alléén PERSON. Een reeks moet uit minstens twee
kapitaalwoorden bestaan, zodat losse medische afkortingen (COPD, ME, MRI) —
in dit corpus veruit de meest voorkomende kapitalen — niet meedoen. Wat daar
nog doorheen komt zijn vaste briefwendingen; die vangt de denylist hieronder.

De denylist-filter van ``nl_gliner`` doet hetzelfde werk, maar dat module-
niveau importeert Presidio's ``GLiNERRecognizer`` en daarmee torch. Deze
herscan draait in het standaard redactiepad, dat torch-vrij moet blijven,
dus staat hier een eigen kleine variant.
"""

from __future__ import annotations

import os
import re

from presidio_analyzer import AnalyzerEngine, RecognizerResult

CAPS = "A-ZÄËÏÖÜÁÉÍÓÚÀÈÌÒÙÂÊÎÔÛÇÑ"
"""Hoofdletters inclusief de accenten die in Nederlandse namen voorkomen."""

CAPS_WORD = rf"[{CAPS}][{CAPS}'’-]+"
"""Kapitaalwoord van minstens twee tekens; losse initialen tellen niet mee."""

CAPS_RUN_RE = re.compile(rf"{CAPS_WORD}(?:[ \t.,:;()/\\-]+{CAPS_WORD})+")
"""Twee of meer kapitaalwoorden aaneen, gescheiden door leestekens/spaties."""

RESCAN_ENTITIES: tuple[str, ...] = ("PERSON",)

CAPS_DENYLIST: frozenset[str] = frozenset(
    {
        "let op",
        "let",
        "vriendelijke groet",
        "met vriendelijke groet",
        "hartelijke groet",
        "groet",
        "groeten",
        "belangrijke informatie",
        "informatie",
        "attentie",
        "attentie van",
        "betreft",
        "onderwerp",
        "bijlage",
        "bijlagen",
        "spoed",
        "vertrouwelijk",
        "persoonlijk",
        "niet nuchter",
        "geachte heer",
        "geachte mevrouw",
        "geachte heer mevrouw",
        "de heer",
        "mevrouw",
        "heer",
        "dhr",
        "mevr",
    }
)
"""Vaste briefwendingen die na kapitalisatie als naam scoren. Vergelijkbaar
met ``GLINER_DENYLIST``, maar toegespitst op wat kapitaalreeksen opleveren."""

MIN_SPAN_LENGTH = 2


def caps_rescan_enabled() -> bool:
    """Lees ``PII_CAPS_RESCAN_ENABLED`` (default aan).

    Standaard aan: de herscan dicht een gat dat in productie is geraakt.
    De schakelaar is er om hem uit te kunnen zetten als de extra spaCy-ronde
    ergens te duur blijkt, niet als opt-in.
    """
    return os.environ.get("PII_CAPS_RESCAN_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def find_caps_runs(text: str) -> list[tuple[int, int]]:
    """Posities van kapitaalreeksen van minstens twee woorden."""
    return [(m.start(), m.end()) for m in CAPS_RUN_RE.finditer(text)]


def normalize_caps(text: str, runs: list[tuple[int, int]]) -> str | None:
    """Geef ``text`` terug met elke reeks in normale kapitalisatie.

    Levert ``None`` op als de lengte toch verandert — dan klopt de
    offset-gelijkheid niet meer en is stilzwijgend doorgaan gevaarlijker dan
    de herscan overslaan. Bij Nederlandse tekst gebeurt dat niet, maar
    ``str.title()`` geeft die garantie niet voor elk Unicode-teken.
    """
    chars = list(text)
    for start, end in runs:
        chars[start:end] = list(text[start:end].title())
    normalized = "".join(chars)
    return normalized if len(normalized) == len(text) else None


def filter_caps_denylist(
    results: list[RecognizerResult], text: str
) -> list[RecognizerResult]:
    """Gooi te korte spans en vaste briefwendingen weg."""
    kept: list[RecognizerResult] = []
    for result in results:
        stripped = text[result.start : result.end].strip(" \t.,:;()-")
        if len(stripped) < MIN_SPAN_LENGTH:
            continue
        if stripped.casefold() in CAPS_DENYLIST:
            continue
        kept.append(result)
    return kept


def rescan_caps(
    analyzer: AnalyzerEngine,
    text: str,
    entities: list[str] | None,
    threshold: float,
) -> list[RecognizerResult]:
    """Extra PERSON-vondsten binnen kapitaalreeksen.

    Geeft een lege lijst terug zodra er niets te herscannen valt, zodat de
    tweede spaCy-ronde alleen kosten maakt bij tekst die kapitalen bevat.
    """
    scoped = [e for e in RESCAN_ENTITIES if entities is None or e in entities]
    if not scoped:
        return []

    runs = find_caps_runs(text)
    if not runs:
        return []

    normalized = normalize_caps(text, runs)
    if normalized is None:
        return []

    results = analyzer.analyze(
        text=normalized,
        language="nl",
        entities=scoped,
        score_threshold=threshold,
    )
    touching = [
        r for r in results if any(r.start < end and r.end > start for start, end in runs)
    ]
    return filter_caps_denylist(touching, text)
