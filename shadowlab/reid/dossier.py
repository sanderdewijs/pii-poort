"""Synthetische dossiers voor de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §3, stap 2. Per fictieve
persoon een vrijetekstdossier dat de quasi-identifiers draagt zoals een echt
dossier dat zou doen (geboortejaar, regio, beroep, aandoening) plus een directe
identifier (de naam) die de redactor hoort weg te halen. Na redactie blijft het
quasi-profiel over — de ingang voor de meetlat.

Elk dossier draagt zijn eigen grondwaarheid mee: welke quasi-surfaces erin staan
(zodat na redactie te bepalen is wat overleefde) en welke directe identifier de
redactor moet verwijderen. Alles synthetisch en reproduceerbaar via de seed;
deze module leest nooit de vault.

Bewust losgekoppeld van de canary-templates: die dienen een ander doel
(gelabelde PII injecteren met moeilijkheidsgraden). Hier gaat het om
quasi-identifiers die natuurlijk in proza staan. Samenvoegen kan later, als het
iets oplevert.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from shadowlab.reid.populatie import QUASI_VELDEN, Persoon

# Synthetische namen. Klein, maar genoeg variatie dat de naam geen constante is;
# de naam is een directe identifier en hoort door de redactor te verdwijnen.
_VOORNAMEN: tuple[str, ...] = (
    "Sanne", "Tom", "Fatima", "Youssef", "Emma", "Daan", "Lotte", "Bram",
    "Aisha", "Ruben", "Noor", "Thijs", "Yara", "Sem", "Julia", "Kees",
)
_ACHTERNAMEN: tuple[str, ...] = (
    "de Vries", "Jansen", "El Amrani", "Bakker", "Visser", "Yilmaz", "Smit",
    "Koning", "Willemsen", "Dijkstra", "Peeters", "Hendriks", "Mulder", "Vos",
)

# Vrijetekst-sjablonen. Elk draagt alle vier de quasi-velden plus {naam}, zodat
# het residuele profiel na redactie volledig aanwezig is. Meer dan één vorm,
# zodat de meting niet op één formulering leunt.
_SJABLONEN: tuple[str, ...] = (
    "Aanmelding {naam}, geboren in {jaar}, woonachtig in de regio {regio}. "
    "Werkt als {beroep}. Meldt zich met {aandoening}; de klachten spelen al "
    "enkele jaren en werken lukt steeds minder.",
    "Betreft {naam} (geboortejaar {jaar}). Beroep: {beroep}, regio {regio}. "
    "Voorgeschiedenis: {aandoening}, in de loop der jaren toegenomen. Verzoek "
    "om beoordeling en verwijzing.",
    "Cliënt {naam} uit de regio {regio}, {beroep} van beroep, geboren in "
    "{jaar}. Hulpvraag rond {aandoening}. Eerdere trajecten liepen vast.",
    "Geachte collega, ik verwijs {naam}, {jaar} geboren, werkzaam als {beroep} "
    "in de regio {regio}. Beeld passend bij {aandoening}. Graag uw oordeel over "
    "het vervolg.",
)


@dataclass(frozen=True)
class Dossier:
    """Eén synthetisch dossier met zijn grondwaarheid.

    ``quasi`` bevat per quasi-veld de surface zoals die in de tekst staat; die
    surfaces horen na redactie te blijven staan en vormen het profiel waarop de
    echte ``k`` rust. ``directe`` bevat de identifier(s) die de redactor hoort
    weg te halen (nu: de naam).
    """

    persoon_id: int
    tekst: str
    quasi: dict[str, str]
    directe: dict[str, str]


def _naam(rng: random.Random) -> str:
    return f"{rng.choice(_VOORNAMEN)} {rng.choice(_ACHTERNAMEN)}"


def genereer_dossier(
    persoon: Persoon, rng: random.Random, velden: Sequence[str] = QUASI_VELDEN
) -> Dossier:
    """Bouw één dossier voor ``persoon`` met de gegeven random-bron.

    De quasi-surfaces zijn exact de attributen van de persoon (jaartal als
    tekst), zodat de ``k`` uit ``anonimiteitsset(populatie, velden)`` één op één
    bij dit dossier hoort.
    """
    quasi = {
        "geboortejaar": str(persoon.geboortejaar),
        "regio": persoon.regio,
        "beroep": persoon.beroep,
        "aandoening": persoon.aandoening,
    }
    naam = _naam(rng)
    sjabloon = rng.choice(_SJABLONEN)
    tekst = sjabloon.format(
        naam=naam,
        jaar=quasi["geboortejaar"],
        regio=quasi["regio"],
        beroep=quasi["beroep"],
        aandoening=quasi["aandoening"],
    )
    return Dossier(
        persoon_id=persoon.id,
        tekst=tekst,
        quasi={veld: quasi[veld] for veld in velden},
        directe={"PERSON": naam},
    )


def genereer_dossiers(
    populatie: Sequence[Persoon],
    *,
    seed: int,
    velden: Sequence[str] = QUASI_VELDEN,
) -> list[Dossier]:
    """Eén dossier per persoon, reproduceerbaar via ``seed``.

    De naam en de sjabloonkeuze variëren per dossier maar liggen vast voor een
    gegeven seed — een guardtest en een navraagbare rapportage leunen daarop.
    """
    rng = random.Random(seed)
    return [genereer_dossier(persoon, rng, velden) for persoon in populatie]
