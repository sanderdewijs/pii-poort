"""Synthetische populatie voor de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.1. Een populatie van
fictieve personen met gecontroleerde verdelingen van quasi-identifiers. Omdat de
populatie bekend is, is de echte anonimiteitsset ``k`` per profiel exact te
berekenen — de grondwaarheid waartegen het meetlat-model gescoord wordt.

Geen echte persoonsgegevens: alles is synthetisch en reproduceerbaar via de
seed. Deze module leest nooit de vault en schrijft geen dossierinhoud.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

# Bereik inclusief. Breed genoeg dat het geboortejaar alleen zelden uniek maakt;
# de combinatie met de andere velden doet het werk.
DEFAULT_GEBOORTEJAREN = (1945, 2005)

# Grove regio's, geen woonplaatsen: dat is het niveau dat na redactie kan
# blijven staan (de woonplaats zelf zit in known_entities en gaat eruit).
DEFAULT_REGIOS: tuple[str, ...] = (
    "Groningen", "Friesland", "Drenthe", "Overijssel", "Gelderland",
    "Utrecht", "Flevoland", "Noord-Holland", "Zuid-Holland", "Zeeland",
    "Noord-Brabant", "Limburg",
)

DEFAULT_BEROEPEN: tuple[str, ...] = (
    "leerkracht", "verpleegkundige", "monteur", "boekhouder", "chauffeur",
    "kok", "timmerman", "kapper", "verkoper", "ICT'er", "schilder",
    "receptionist", "hovenier", "lasser", "postbode",
)

# Een lange staart aan aandoeningen, met een paar zeldzame: juist die maken een
# profiel uniek, en dat is het interessante geval voor de meting.
DEFAULT_AANDOENINGEN: tuple[str, ...] = (
    "postvirale klachten", "chronische vermoeidheid", "lage rugklachten",
    "migraine", "artrose", "diabetes type 2", "COPD", "burn-out",
    "reuma", "fibromyalgie", "ziekte van Crohn", "MS", "sarcoïdose",
    "ALS", "syndroom van Ehlers-Danlos", "ziekte van Pompe",
    "thoracic outlet syndroom", "erythromelalgie", "narcolepsie", "lymeziekte",
)

# De quasi-identifiers die na redactie kunnen blijven staan en samen het
# mozaïekoppervlak vormen. De volgorde is de sleutelvolgorde van een profiel.
QUASI_VELDEN: tuple[str, ...] = ("geboortejaar", "regio", "beroep", "aandoening")


@dataclass(frozen=True)
class Persoon:
    """Eén fictieve persoon. Geen naam, geen echte identificator — alleen de
    quasi-identifiers waarop de herleidbaarheid rust."""

    id: int
    geboortejaar: int
    regio: str
    beroep: str
    aandoening: str

    def profiel(self, velden: Sequence[str] = QUASI_VELDEN) -> tuple:
        """De waardencombinatie op ``velden`` — de sleutel voor de k-telling."""
        return tuple(getattr(self, veld) for veld in velden)


def genereer_populatie(
    n: int,
    *,
    seed: int,
    geboortejaren: tuple[int, int] = DEFAULT_GEBOORTEJAREN,
    regios: Sequence[str] = DEFAULT_REGIOS,
    beroepen: Sequence[str] = DEFAULT_BEROEPEN,
    aandoeningen: Sequence[str] = DEFAULT_AANDOENINGEN,
) -> list[Persoon]:
    """Bouw ``n`` fictieve personen, reproduceerbaar via ``seed``.

    Dezelfde seed en dezelfde verdelingen geven dezelfde populatie — een
    guardtest leunt daarop, en een rapportage moet navraagbaar zijn.
    """
    if n < 0:
        raise ValueError("n mag niet negatief zijn")
    rng = random.Random(seed)
    lo, hi = geboortejaren
    if lo > hi:
        raise ValueError("geboortejaren: ondergrens ligt boven de bovengrens")
    personen: list[Persoon] = []
    for i in range(n):
        personen.append(
            Persoon(
                id=i,
                geboortejaar=rng.randint(lo, hi),
                regio=rng.choice(tuple(regios)),
                beroep=rng.choice(tuple(beroepen)),
                aandoening=rng.choice(tuple(aandoeningen)),
            )
        )
    return personen


def anonimiteitsset(
    populatie: Sequence[Persoon], velden: Sequence[str] = QUASI_VELDEN
) -> dict[int, int]:
    """De echte ``k`` per persoon: hoeveel personen delen dit profiel.

    ``k = 1`` is uniek herleidbaar op ``velden``; hoge ``k`` is veilig. Minder
    velden (na strengere redactie) geeft hogere ``k`` — dat is precies de knop
    die de meting onderzoekt.
    """
    tellingen: Counter[tuple] = Counter(p.profiel(velden) for p in populatie)
    return {p.id: tellingen[p.profiel(velden)] for p in populatie}


def k_verdeling(
    ks: Sequence[int], drempels: Sequence[int] = (1, 5, 10)
) -> dict[str, float]:
    """Aandeel personen met ``k <= drempel``, per drempel.

    De uitkomst is de kern van vraag B: "in X% van de dossiers is de echte
    ``k`` niet groter dan de drempel" — hoe kleiner die drempel-massa, hoe beter.
    """
    n = len(ks)
    if n == 0:
        return {}
    verdeling: dict[str, float] = {}
    for drempel in drempels:
        label = "k=1" if drempel == 1 else f"k<={drempel}"
        verdeling[label] = sum(1 for k in ks if k <= drempel) / n
    return verdeling
