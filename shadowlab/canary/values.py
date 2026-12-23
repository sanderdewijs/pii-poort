"""
Canary value generators: synthetic Dutch PII with valid checksums.

Two hard rules:

1. **A canary must never be a real person's data.** BSNs are drawn from the
   RvIG test range (999.97x.xxx–999.99x.xxx, never issued to citizens),
   IBANs use the fictitious bank code ``TSTB``, e-mail uses the reserved
   ``example.nl`` domain. Names and addresses cannot be made collision-free
   (every plausible Dutch name exists somewhere), which is exactly why the
   manifest records them as synthetic.
2. **A canary must be findable by an honest detector.** Checksums are valid,
   formats are real — a canary that no recognizer *could* match measures
   nothing.

The elfproef/mod-97 helpers here are *constructive* (they compute check
digits); ``app.recognizers`` only validates. A cross-check test guards
against the two drifting apart.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

# ---------------------------------------------------------------- checksums

_BSN_WEIGHTS = [9, 8, 7, 6, 5, 4, 3, 2, -1]


def passes_elfproef(value: str) -> bool:
    digits = [int(c) for c in value if c.isdigit()]
    if len(digits) != 9 or all(d == 0 for d in digits):
        return False
    return sum(d * w for d, w in zip(digits, _BSN_WEIGHTS, strict=True)) % 11 == 0


def passes_mod97(iban: str) -> bool:
    cleaned = iban.replace(" ", "").upper()
    if len(cleaned) != 18 or not cleaned.startswith("NL"):
        return False
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return int(numeric) % 97 == 1


# --------------------------------------------------------------- generators


@dataclass(frozen=True)
class CanaryValue:
    type: str
    canonical: str


def generate_bsn(rng: random.Random) -> CanaryValue:
    """Valid-elfproef BSN in the RvIG test range 99997xxxx–99999xxxx."""
    while True:
        first8 = [9, 9, 9, 9, rng.choice([7, 8, 9]), *(rng.randrange(10) for _ in range(3))]
        check = sum(d * w for d, w in zip(first8, _BSN_WEIGHTS[:8], strict=True)) % 11
        if check <= 9:
            return CanaryValue("NL_BSN", "".join(map(str, [*first8, check])))


def generate_iban(rng: random.Random) -> CanaryValue:
    """Valid mod-97 NL IBAN at the fictitious bank ``TSTB``."""
    account = f"{rng.randrange(10**10):010d}"
    bban = f"TSTB{account}"
    numeric = "".join(str(ord(c) - 55) if c.isalpha() else c for c in bban + "NL00")
    check = 98 - int(numeric) % 97
    return CanaryValue("NL_IBAN", f"NL{check:02d}{bban}")


_FIRST_NAMES = [
    "Jeroen", "Marieke", "Willem", "Anouk", "Pieter", "Sanne", "Bastiaan", "Lotte",
    "Ruben", "Femke", "Casper", "Yvonne", "Thijs", "Nadia", "Gerben", "Ilse",
    "Maarten", "Esmee", "Koen", "Rosanne",
]
_TUSSENVOEGSELS = ["van", "de", "van der", "van den", "ter", "in 't", "op de"]
_LAST_NAMES = [
    "Wildeboer", "Kastermans", "Roelvink", "Bruggenwirth", "Slotemaker", "Veenhuizen",
    "Aardenburg", "Molenkamp", "Wagemakers", "Sterrenburg", "Hooijberg", "Kraaijenbrink",
    "Lindeboom", "Zwiersen", "Ottenhof", "Ravensbergen",
]


@dataclass(frozen=True)
class PersonName:
    first: str
    tussen: str | None
    last: str

    @property
    def full(self) -> str:
        return " ".join(p for p in (self.first, self.tussen, self.last) if p)

    @property
    def initialed(self) -> str:
        """``J. van der Wildeboer`` — the form that trips up naive NER."""
        return " ".join(p for p in (f"{self.first[0]}.", self.tussen, self.last) if p)


def generate_person(rng: random.Random) -> CanaryValue:
    name = _person(rng)
    return CanaryValue("PERSON", name.full)


def _person(rng: random.Random) -> PersonName:
    last = rng.choice(_LAST_NAMES)
    if rng.random() < 0.2:  # compound married name
        other = rng.choice([n for n in _LAST_NAMES if n != last])
        last = f"{last}-{other}"
        tussen = None
    else:
        tussen = rng.choice(_TUSSENVOEGSELS) if rng.random() < 0.5 else None
    return PersonName(first=rng.choice(_FIRST_NAMES), tussen=tussen, last=last)


def generate_phone(rng: random.Random) -> CanaryValue:
    return CanaryValue("NL_PHONE", f"06{rng.randrange(10**8):08d}")


def generate_email(rng: random.Random) -> CanaryValue:
    name = _person(rng)
    local = f"{name.first}.{name.last.split('-')[0]}".lower().replace(" ", "")
    return CanaryValue("EMAIL_ADDRESS", f"{local}@example.nl")


# NL postcodes never end in SA, SD or SS (unissued combinations).
_POSTCODE_FORBIDDEN = {"SA", "SD", "SS"}
_STREETS = [
    "Meridiaanhof", "Wilgenstede", "Kortenaerkade", "Zilvermeeuwstraat", "Beukenhorst",
    "Ravelijnsingel", "Turfschipperslaan", "Hondsdrafweg", "Amperestraat", "Klaproosdreef",
]
_CITIES = ["Zwolle", "Amersfoort", "Breda", "Alkmaar", "Deventer", "Gouda", "Venlo", "Assen"]


def generate_address(rng: random.Random) -> CanaryValue:
    while True:
        letters = "".join(rng.choice("ABCDEFGHIJKLMNOPRSTUVWXYZ") for _ in range(2))
        if letters not in _POSTCODE_FORBIDDEN:
            break
    postcode = f"{rng.randrange(1000, 10000)} {letters}"
    return CanaryValue(
        "ADDRESS",
        f"{rng.choice(_STREETS)} {rng.randrange(1, 300)}, {postcode} {rng.choice(_CITIES)}",
    )


def generate_polis(rng: random.Random) -> CanaryValue:
    return CanaryValue("POLIS", f"ZP{rng.randrange(10**7):07d}")


def _generate_year(naam: str, ondergrens: int, bovengrens: int):
    """Fabriek voor een jaartal uit een afgebakend venster.

    Bruikbaarheidscanary (``datum-operator-ontwerp.md`` §5). Cliënten vertellen
    hun klachtenverloop in losse jaartallen, en juist volgorde en afstand zijn
    wat een extern model nodig heeft. Deze waarden horen er teken voor teken
    ongewijzigd uit te komen; ze meten dus niet wat er te véél doorheen komt
    maar wat er te veel wéggaat.

    Drie vensters die elkaar niet overlappen, en niet drie keer hetzelfde
    bereik: zo zijn de jaren altijd verschillend en altijd oplopend. Twee keer
    hetzelfde jaar zou "ongewijzigd" dubbelzinnig maken, en een omgekeerde
    volgorde zou de tijdlijn die het sjabloon vertelt onzinnig maken.
    """

    def generator(rng: random.Random) -> CanaryValue:
        return CanaryValue(naam, str(rng.randrange(ondergrens, bovengrens)))

    return generator


# Drie registersleutels voor wat inhoudelijk één soort waarde is, omdat het
# venster bij de sleutel hoort: ``GENERATORS`` koppelt één type aan één
# generator, en ``test_all_generators_registered`` eist dat een generator zijn
# eigen sleutel teruggeeft. Die invariant is het waard — zonder drie vensters
# kan hetzelfde jaar twee keer vallen, en dan is "ongewijzigd" niet meer
# eenduidig te meten omdat één van de twee ongemerkt mag sneuvelen.
generate_year_early = _generate_year("DATE_YEAR_EARLY", 1998, 2004)
generate_year_mid = _generate_year("DATE_YEAR_MID", 2005, 2011)
generate_year_late = _generate_year("DATE_YEAR_LATE", 2012, 2019)


def generate_date(rng: random.Random) -> CanaryValue:
    """Volledige consultdatum in NL-notatie: ``14-02-2019``.

    Reductiecanary (``datum-operator-ontwerp.md`` §5). Verwachting is een
    derde uitkomst naast geredigeerd en gemist: de dag verdwijnt, het jaar
    blijft. Zolang de datumoperator niet is uitgerold (stap 5 van de
    uitrolvolgorde) kan deze canary die uitkomst niet halen; dat is het
    nulpunt waartegen de uitrol straks gelezen wordt, geen regressie.

    Twee keuzes die het sjabloon eerlijk houden:

    *Dag boven de twaalfde*, zodat de datum niet als maand-dag-jaar te lezen
    is en de meting niet van de notatiekeuze van een herkenner afhangt.

    *Een jaartal uit de laatste jaren*, zodat de waarde onmogelijk als
    geboortedatum te lezen is. De geboortedatum is in dit stelsel juist géén
    datum-in-vrije-tekst maar een anker dat via het manifest een token wordt
    (``docs/datum-operator-ontwerp.md`` §1). De canary-runner stuurt
    geen ``known_entities``, dus een geboortedatum hoort hier helemaal niet
    te staan; een 1965 achter "eerste consult op" zou precies die twee
    regimes door elkaar halen in de ground truth.
    """
    dag = rng.randrange(13, 29)
    maand = rng.randrange(1, 13)
    jaar = rng.randrange(2016, 2026)
    return CanaryValue("DATE_FULL", f"{dag:02d}-{maand:02d}-{jaar}")


ZORGREGELS: tuple[str, ...] = (
    "Kunstmatige beademing ja",
    "Kunstmatige beademing nee",
    "Opname op intensive care nee",
    "Opname op intensive care ja",
    "Reanimatie nee",
    "Behandelbeperking besproken ja",
    "Toediening bloedproducten ja",
)
"""Medische regels uit een bouwsteenblok, zoals ze onder een labelregel staan.

Geen persoonsgegeven: een canary van dit type hoort te **blijven staan**
(``expect=blijft``). Hij meet de over-redactie over de regelgrens
(``docs/regelgrens-overredactie-ontwerp.md`` §5). De eerste twee woorden
beginnen met een hoofdletter en staan niet in ``NAME_STOPWORDS``; precies
daarom pakte ``name_extend`` ze."""


def generate_zorgregel(rng: random.Random) -> CanaryValue:
    return CanaryValue("ZORGREGEL", rng.choice(ZORGREGELS))


GENERATORS = {
    "NL_BSN": generate_bsn,
    "NL_IBAN": generate_iban,
    "PERSON": generate_person,
    "NL_PHONE": generate_phone,
    "EMAIL_ADDRESS": generate_email,
    "ADDRESS": generate_address,
    "POLIS": generate_polis,
    "DATE_YEAR_EARLY": generate_year_early,
    "DATE_YEAR_MID": generate_year_mid,
    "DATE_YEAR_LATE": generate_year_late,
    "DATE_FULL": generate_date,
    "ZORGREGEL": generate_zorgregel,
}
