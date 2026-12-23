"""Namen achter een labelregel: ``Verificatie door: <naam>``.

Meetaanleiding
--------------
Shadowlab, een productiebatch: in een medische brief met een
bijlage van zorginformatiebouwstenen bleef de volledige naam van een
zorgmedewerker ongeredigeerd staan, telkens in de vorm::

    Verificatie door: <voornaam> <tussenvoegsel> <achternaam>
    Kunstmatige beademing ja

De gliner- en ollama-laag van shadowlab vonden hem achteraf; de redactor zelf
had niets. Ontwerp en diagnose: ``docs/labelregel-namen-ontwerp.md``.

Wat deze tests uit elkaar trekken
---------------------------------
De eerste verdenking was het regeleinde direct achter de naam: in het record
stond er telkens een ``\\n``. Dat is weerlegd. spaCy herkent de naam wél als
entiteit, maar geeft hem in een labelregel een ander label dan PERSON
(``WORK_OF_ART``, ``ORG``, ``LANGUAGE``, ``LOC``). Presidio negeert die labels
of maakt er een locatie van, en de naam blijft staan — met een spatie
erachter net zo goed als met een regeleinde.

* ``test_basislijn_in_een_zin``          — dezelfde namen in lopende tekst:
                                            daar gaat het goed. Slaagt nu.
* ``test_naam_na_labelregel``            — het gat, gedicht door
                                            ``app/label_rescan.py``. Regressietest.
* ``test_naam_met_titel_na_labelregel``  — hetzelfde met ``mw.`` ervoor.
* ``test_regeleinde_is_niet_de_oorzaak`` — spatie en ``\\n`` geven hetzelfde
                                            resultaat. Slaagt nu.
* ``test_spacy_ziet_een_ander_label``    — de diagnose zelf. Slaagt nu; slaat
                                            hij om, dan klopt de diagnose niet
                                            meer en zegt de rest minder.
* ``test_geen_naam_achter_het_label``    — precisierem voor de reparatie:
                                            afdelingen en functies achter het
                                            label worden geen PERSON. Slaagt nu.
* ``test_volgende_regel_blijft_staan``   — de omgekeerde fout: een naamspan
                                            loopt door tot in de volgende regel
                                            en maskeert medische inhoud.
                                            ``xfail(strict=True)``.

Waarom ``strict``: een gat dat dichtgaat maakt de suite rood op XPASS, zodat
het merkteken eraf moet. Zo ging het op 03-12-2026 met de twee gat-tests
(labelherscan) en met de over-redactietest (regelgrensknip,
``docs/regelgrens-overredactie-ontwerp.md``).

De namen zijn verzonnen en gekozen omdat ze het gedrag van
``nl_core_news_lg`` 3.7.0 betrouwbaar reproduceren; met een ander model kunnen
andere namen nodig zijn. Geen van de namen komt uit het productierecord.
"""

from __future__ import annotations

import re

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


LABELS = ["Verificatie door:", "Uitgevoerd door:", "Behandelaar:"]

GAP_NAMES = ["Kalka Smit", "Zalka Smit", "Zalka Hoekstra", "Nova Hoekstra"]
"""Namen die in lopende tekst wél en achter een labelregel níet geredigeerd
worden. Elk paar laat een ander spaCy-label zien; zie het ontwerpdocument §2."""

TITLED_GAP_NAMES = ["mw. Nova Hoekstra"]
"""Een titel vóór de naam. Met ``mw.`` blijft het gat bestaan: spaCy maakt van
``mw`` een PERSON en laat de naam erachter liggen. Met ``dr.`` of ``drs.``
vindt spaCy de naam wél, maar loopt de span door in de volgende regel; dat is
het geval van ``test_volgende_regel_blijft_staan``, geen gat."""

NIET_NAMEN = [
    "afdeling Cardiologie",
    "Huisarts",
    "Maag-darm-leverarts",
    "patiënt en echtgenoot",
    "Dermatologie",
    "Cardiologie",
    "Laboratorium Klinische Chemie",
    "Spoedeisende Hulp",
    "Polikliniek Interne",
]
"""Waarden achter een label die geen naam zijn. Ze krijgen nu geen
PERSON-span; de naamvormregel uit het ontwerp §4 zou de laatste vijf zonder
extra rem wél tot PERSON maken (gemeten 03-12-2026)."""

VOLGENDE_REGEL = "Kunstmatige beademing ja"


def record(label: str, name: str, sep: str = "\n") -> str:
    """De vorm van het productierecord, met verzonnen inhoud."""
    return (
        "Bijlage: bekende zorginformatiebouwstenen\n"
        "Reanimatie ja\n"
        f"{label} {name}{sep}{VOLGENDE_REGEL}\n"
        "Beleid op: 12-03-2024\n"
    )


def redacted_ranges(analyzer, text: str) -> list[tuple[int, int, str]]:
    """Geredigeerde spans via het echte servicepad."""
    results = analyze_text(analyzer, text, None)
    return [(c.start, c.end, c.entity_type) for c in select_spans(text, results, [])]


def exposed_words(analyzer, text: str, name: str) -> list[str]:
    """Woorden van ``name`` die buiten elke geredigeerde span vallen.

    De maat is blootstelling, niet het type: een naam die als LOCATION wordt
    gemaskeerd lekt niet, ook al staat hij onder het verkeerde type in de
    vault. Tussenvoegsels tellen niet mee.
    """
    start = text.index(name)
    ranges = redacted_ranges(analyzer, text)
    exposed = []
    for m in re.finditer(r"\S+", name):
        w_start, w_end = start + m.start(), start + m.end()
        if m.group(0).islower():
            continue
        if not any(s <= w_start and w_end <= e for s, e, _ in ranges):
            exposed.append(m.group(0))
    return exposed


@pytest.mark.parametrize("name", GAP_NAMES)
def test_basislijn_in_een_zin(analyzer, name: str) -> None:
    """Dezelfde namen in lopende tekst. Hier gaat het nu al goed."""
    text = f"Op die dag is de controle gedaan door {name} op de afdeling.\n"

    assert exposed_words(analyzer, text, name) == []


@pytest.mark.parametrize("label", LABELS)
@pytest.mark.parametrize("name", GAP_NAMES)
def test_naam_na_labelregel(analyzer, label: str, name: str) -> None:
    """Het gemeten productielek, met verzonnen namen. Gedicht door de labelherscan."""
    text = record(label, name)

    assert exposed_words(analyzer, text, name) == [], f"{name} bleef (deels) staan"


@pytest.mark.parametrize("label", LABELS)
@pytest.mark.parametrize("name", TITLED_GAP_NAMES)
def test_naam_met_titel_na_labelregel(analyzer, label: str, name: str) -> None:
    """De titel is geen naamwoord; de herscan moet hem overslaan en de naam erachter pakken."""
    text = record(label, name)

    assert exposed_words(analyzer, text, name) == [], f"{name} bleef (deels) staan"


@pytest.mark.parametrize("label", LABELS)
@pytest.mark.parametrize("name", GAP_NAMES)
def test_regeleinde_is_niet_de_oorzaak(analyzer, label: str, name: str) -> None:
    """Spatie of regeleinde achter de naam maakt voor de uitkomst niets uit.

    Faalt deze, dan speelt het regeleinde toch een rol en moet het ontwerp
    die factor apart behandelen.
    """
    met_regeleinde = exposed_words(analyzer, record(label, name, "\n"), name)
    met_spatie = exposed_words(analyzer, record(label, name, " "), name)

    assert bool(met_regeleinde) == bool(met_spatie)


@pytest.mark.parametrize("name", GAP_NAMES)
def test_spacy_ziet_een_ander_label(analyzer, name: str) -> None:
    """De diagnose: spaCy vindt een entiteit op de naam, maar niet als PERSON.

    Dit onderscheidt het geval van ``test_briefhoofd_namen.py``, waar spaCy
    niets vond. Hier is er een span; hij valt weg op het label.
    """
    text = record("Verificatie door:", name)
    start = text.index(name)
    end = start + len(name)
    doc = analyzer.nlp_engine.nlp["nl"](text)
    labels = {e.label_ for e in doc.ents if e.start_char < end and e.end_char > start}

    assert labels, f"spaCy vond niets op {name}; dan is dit een ander mechanisme"
    assert labels - {"PERSON", "PER"}, f"spaCy labelde {name} als {labels}"


@pytest.mark.parametrize("label", LABELS)
@pytest.mark.parametrize("value", NIET_NAMEN)
def test_geen_naam_achter_het_label(analyzer, label: str, value: str) -> None:
    """Precisierem: wat achter het label staat is niet altijd een naam.

    Specialismen en afdelingen beginnen met een hoofdletter en staan niet in
    ``NAME_STOPWORDS``; zonder de rem uit het ontwerp §4 slaat deze test om.
    """
    text = record(label, value)
    start = text.index(value)
    end = start + len(value)

    persons = [
        text[s:e]
        for s, e, t in redacted_ranges(analyzer, text)
        if t == "PERSON" and s < end and e > start
    ]
    assert persons == [], f"{value!r} werd als PERSON gemaskeerd: {persons}"


@pytest.mark.parametrize(
    "name", ["Anna Zwiersen", "Femke de Boer", "Mees Jansen", "dr. Kalka Smit"]
)
def test_volgende_regel_blijft_staan(analyzer, name: str) -> None:
    """Een naam die wél gevonden wordt, mag de volgende regel niet meenemen.

    Nu loopt de span door: spaCy levert soms ``<naam>\\nKunstmatige beademing
    ja`` als één entiteit, en anders trekt ``name_extend`` het hoofdletterwoord
    op de volgende regel erbij. In beide gevallen verdwijnt medische inhoud
    achter een naamtoken.
    """
    text = record("Verificatie door:", name)
    line_start = text.index(VOLGENDE_REGEL)

    overlapping = [
        text[s:e]
        for s, e, _ in redacted_ranges(analyzer, text)
        if s < line_start + len(VOLGENDE_REGEL) and e > line_start
    ]
    assert overlapping == [], f"de volgende regel werd meegemaskeerd: {overlapping}"
