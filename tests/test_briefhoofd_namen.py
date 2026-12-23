"""Namen in een briefhoofd: initialen, buitenlandse achternamen, of allebei.

Meetaanleiding
--------------
Shadowlab, een productiebatch: een naam in de vorm van
``W.V. Williamson`` (verzonnen) bleef volledig ongeredigeerd in een medisch
briefhoofd::

    Betreft: W.V. Williamson, geb. ##################

De geboortedatum ging wél weg, de naam niet. Het gelekte oppervlak besloeg
precies ``W.V. Williamson`` — de hele naam, niet alleen de achternaam. Dat
onderscheid is diagnostisch: ``name_extend`` is positioneel en breidt een
bestáánde PERSON-span uit naar het hoofdletterwoord erachter. Bij een partieel
lek ontbreekt alleen de uitbreiding; hier ontbrak de span zelf. spaCy heeft dus
niets herkend, en er viel niets uit te breiden.

Wat deze tests uit elkaar trekken
---------------------------------
Drie kandidaat-oorzaken, die je alleen los kunt beoordelen als je ze apart
varieert:

1. **initialen** — ``W.V.`` verstoort de tokenisatie; punten zijn voor spaCy
   zinsgrenzen tenzij ze in de afkortingenlijst staan.
2. **buitenlandse achternaam** — ``nl_core_news_lg`` is op Nederlandse tekst
   getraind. Die bevat volop buitenlandse namen, dus dit is niet vanzelf de
   oorzaak, maar het is wel de eerste verdenking bij een Engelse achternaam.
3. **briefhoofd** — ``Betreft:`` is geen zin. De NER-laag leunt op syntaxis en
   die is hier afwezig. Dezelfde zwakte dook eerder op bij ``ATTENTIE VAN:``
   (zie ``test_caps_rescan.py``), toen met kapitalisatie als extra handicap.

De matrix hieronder varieert die drie onafhankelijk. Welke tests falen, wijst
de oorzaak aan:

* faalt alleen bij initialen        -> tokenisatie; los het op in de tokenizer
                                       of met een initialen-herscan.
* faalt alleen bij buitenlandse namen -> vocabulaire; overweeg een tweede model
                                       of een gliner-laag in het redactiepad.
* faalt alleen in briefhoofden      -> syntaxis; een header-herscan analoog aan
                                       ``caps_rescan`` is dan de goedkoopste weg.
* faalt in combinaties              -> de factoren stapelen; begin bij de
                                       goedkoopste die de productiecasus dekt.

Alle namen zijn verzonnen, ook ``W.V. Williamson``: die heeft de vorm van de
gemeten casus, niet de naam eruit. De rest is bewust gevarieerd in herkomst en
lengte.
"""

from __future__ import annotations

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def redacted_types(analyzer, text: str) -> dict[str, str]:
    """Map van geredigeerde tekst → entiteitstype, via het echte servicepad."""
    results = analyze_text(analyzer, text, None)
    return {text[c.start : c.end]: c.entity_type for c in select_spans(text, results, [])}


def surname_is_covered(analyzer, text: str, surname: str) -> bool:
    """Is de achternaam als PERSON geredigeerd?

    De achternaam is de maatstaf, niet de volledige span: shadowlab liet zien
    dat een lek vrijwel altijd de achternaam is die blijft staan. Gaat die weg,
    dan is het record niet meer tot een persoon te herleiden via deze naam.
    """
    return any(
        surname in span and entity == "PERSON"
        for span, entity in redacted_types(analyzer, text).items()
    )


NL_SURNAMES = ["Zwiersen", "Veenhuizen", "Slotemaker"]
FOREIGN_SURNAMES = ["Williamson", "Kowalski", "Fitzgerald"]


# --- factor 1: initialen, in een gewone zin -------------------------------


@pytest.mark.parametrize("surname", NL_SURNAMES + FOREIGN_SURNAMES)
def test_voluit_in_een_zin(analyzer, surname: str) -> None:
    """Basislijn: voornaam voluit, gewone zin. Hier hoort niets mis te gaan."""
    text = f"Vorige week belde Anna {surname} over de uitslag van het onderzoek."

    assert surname_is_covered(analyzer, text, surname), f"{surname} bleef staan"


@pytest.mark.parametrize("surname", NL_SURNAMES + FOREIGN_SURNAMES)
def test_initialen_in_een_zin(analyzer, surname: str) -> None:
    """Alleen de initialen verschillen van de basislijn."""
    text = f"Vorige week belde A.J. {surname} over de uitslag van het onderzoek."

    assert surname_is_covered(analyzer, text, surname), f"{surname} bleef staan"


# --- factor 3: briefhoofd -------------------------------------------------


@pytest.mark.parametrize("surname", NL_SURNAMES + FOREIGN_SURNAMES)
def test_voluit_in_briefhoofd(analyzer, surname: str) -> None:
    """Briefhoofd zonder initialen: isoleert de syntaxis-factor."""
    text = f"Betreft: Anna {surname}, geb. 14-03-1968\nPagina 1 / 2"

    assert surname_is_covered(analyzer, text, surname), f"{surname} bleef staan"


@pytest.mark.parametrize("surname", NL_SURNAMES + FOREIGN_SURNAMES)
def test_initialen_in_briefhoofd(analyzer, surname: str) -> None:
    """Alle drie de factoren samen — de vorm van het productielek."""
    text = f"Betreft: W.V. {surname}, geb. 14-03-1968\nPagina 1 / 2"

    assert surname_is_covered(analyzer, text, surname), f"{surname} bleef staan"


def test_gemeten_productiecasus(analyzer) -> None:
    """Directe regressie op het lek uit een productiebatch.

    Faalt deze terwijl de losse factoren slagen, dan zit het hem in de
    combinatie en niet in één van de drie afzonderlijk.
    """
    text = (
        "neurologische problematiek\n"
        "Betreft: W.V. Williamson, geb. 14-03-1968\n"
        "Pagina 2 / 2\n"
        "waaronder laboratoriumwaarden"
    )

    assert surname_is_covered(analyzer, text, "Williamson"), (
        "Williamson bleef ongeredigeerd — dit is het gemeten productielek"
    )


def test_geboortedatum_gaat_wel_weg(analyzer) -> None:
    """Controlemeting: in het productielek verdween de datum wél.

    Hiermee blijft zichtbaar dat het briefhoofd op zichzelf verwerkt wordt en
    dat het probleem specifiek de naamherkenning is. Slaat deze om, dan is er
    iets anders veranderd en zegt de test hierboven niet meer wat hij bedoelt.
    """
    text = "Betreft: W.V. Williamson, geb. 14-03-1968\nPagina 2 / 2"

    assert any(
        entity == "DATE_TIME" for entity in redacted_types(analyzer, text).values()
    ), "de geboortedatum bleef staan; deze test meet niet meer wat hij moet meten"
