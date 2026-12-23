"""Samengestelde en kleingeschreven namen: de lekken uit de canary-batch van 04-12-2026.

Ontwerp en diagnose: ``docs/samengestelde-namen-ontwerp.md``. Deze module legt
§5 vast voor de vier passes: de linkse uitbreiding (§4.1, ``app/name_extend.py``),
de veldherscan (§4.2, ``app/field_rescan.py``), de labelregel met ``Patiënt:``,
``Cliënt:``, ``Voor:`` en de aanspreekvorm (§4.3, ``app/label_rescan.py``), en de
kleineletterherscan (§4.4, ``app/lower_rescan.py``). De laatste en de eerste
gebruiken de voornamenlijst uit ``app/resources/voornamen.txt`` (§9).

``Maarten op de Kraaijenbrink`` valt onder geen van de vier passes (§8, punt 5)
en staat als ``xfail(strict=True)``: gaat hij ooit dicht, dan wordt de suite
rood op XPASS en moet het merkteken eraf.

Geen enkele naam komt uit een productierecord. De uitgehouden namen
(``HELD_OUT``) zitten bewust niet in de canarypool van
``shadowlab/canary/values.py``, anders meet de test de pool en niet de pas.
"""

from __future__ import annotations

import pytest

from app import field_rescan, label_rescan, lower_rescan, name_extend, voornamen
from app.pseudonymizer import _NER_RECOGNIZERS

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402

BSN = "111222333"
IBAN = "NL91ABNA0417164300"
POLIS = "POL-12345678"
EMAIL = "x.y@example.nl"


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def leaked(analyzer, text: str, name: str) -> str:
    """De tekens van ``name`` die na redactie nog in de tekst staan."""
    start = text.index(name)
    covered: set[int] = set()
    for span in select_spans(text, analyze_text(analyzer, text, None), []):
        covered.update(range(span.start, span.end))
    return "".join(
        ch for i, ch in enumerate(name, start) if i not in covered and not ch.isspace()
    )


# --- Sjabloonvormen, exact zoals in shadowlab/canary/templates.py ------------


def json_polis(name: str) -> str:  # embedded_polis_json
    return (
        f'{{"event": "polis.gekoppeld", "client": "{name}", '
        f'"polis": "{POLIS}", "email": "{EMAIL}"}}'
    )


def logfmt_iban(name: str) -> str:  # embedded_iban_kv
    return f'level=info msg="uitbetaling gepland" client="{name}" iban="{IBAN}"'


def patient_label(name: str) -> str:  # mangled_initialen_met_geboortedatum
    return (
        f"Neurologische problematiek. Patiënt: {name}, geb. {BSN}\n"
        "Verwijzer bekend bij de praktijk."
    )


def intake(name: str) -> str:  # plain_intake
    return f"Intake afgerond voor cliënt {name} (BSN {BSN}). Dossier aangemaakt."


def getuige(name: str) -> str:  # rommel_getuige, slot client
    """In welk rommelsjabloon elke naam op 04-12 zat, staat in het manifest
    van die batch. In dit sjabloon lekken alle acht; in sommige andere gaan
    enkele toevallig wel weg."""
    return f"jan pietersen heeft het ongeluk zien gebeuren en wil verklaren voor {name}"


# --- 1. Regressie op de gemeten lekken (§2) ----------------------------------

GEDICHT = [
    pytest.param(patient_label("R.T. in 't Molenkamp"), "R.T. in 't Molenkamp", id="A-patient"),
    pytest.param(json_polis("Casper Kastermans-Slotemaker"), "Casper Kastermans-Slotemaker",
                 id="A-json"),
    pytest.param(logfmt_iban("Esmee Zwiersen-Molenkamp"), "Esmee Zwiersen-Molenkamp",
                 id="A-logfmt-language"),
    pytest.param(logfmt_iban("Anouk Zwiersen-Ravensbergen"), "Anouk Zwiersen-Ravensbergen",
                 id="A-logfmt-gpe"),
    pytest.param(logfmt_iban("Esmee de Vries"), "Esmee de Vries", id="formaatgat-logfmt"),
    # Productie, §2.4, met een verzonnen naam.
    pytest.param("Mevrouw HMT Veenhuizen, Huisarts", "HMT Veenhuizen", id="P-initialen"),
    pytest.param("Mevrouw HMT VEENHUIZEN, Huisarts", "HMT VEENHUIZEN", id="P-kapitalen"),
    pytest.param("Mevrouw VEENHUIZEN, Huisarts", "VEENHUIZEN", id="P-zonder-initialen"),
    pytest.param("Voor: Veenhuizen  Dorpsstraat 12, 8011 AB Zwolle", "Veenhuizen", id="P-voor"),
    pytest.param("Mevrouw H.M.T. Veenhuizen, Huisarts", "H.M.T. Veenhuizen", id="P-punten"),
    pytest.param(intake("Esmee Zwiersen-Molenkamp"), "Esmee Zwiersen-Molenkamp",
                 id="A-koppelteken-lopende-tekst"),
    *[
        pytest.param(getuige(n), n, id=f"{mech}-{n.split()[0]}")
        for mech, n in [
            ("B", "marieke van den ottenhof"),
            ("B", "sanne sterrenburg"),
            ("B", "koen op de ottenhof"),
            ("B", "thijs zwiersen"),
            ("C", "bastiaan op de molenkamp"),
            ("C", "femke ter sterrenburg"),
            ("C", "maarten ravensbergen"),
            ("C", "rosanne kraaijenbrink-veenhuizen"),
        ]
    ],
]


@pytest.mark.parametrize("text, name", GEDICHT)
def test_gemeten_lek_is_dicht(analyzer, text: str, name: str) -> None:
    assert leaked(analyzer, text, name) == ""


@pytest.mark.xfail(strict=True, reason="valt onder geen pass uit §4 (§8, punt 5)")
def test_voorzetsel_tussenvoegsel_zonder_label(analyzer) -> None:
    name = "Maarten op de Kraaijenbrink"
    assert leaked(analyzer, intake(name), name) == ""


# --- 2. Uitgehouden namen: 20 per vorm, hooguit 1 gemist (§5.2) --------------

HELD_OUT = [
    "Joris Brinkhorst",
    "Liesbeth van Oudenallen",
    "Wouter Heijmerink-Saaltink",
    "Mirjam ter Haseborg",
    "Gijs Pannekoek",
    "Annelies van der Wiel-Bosscher",
    "Daan op den Kamp",
    "Fenna Nijkamp",
    "Hidde Eshuis-Tiemens",
    "Marloes de Jongh",
    "Sjoerd Hoekstra-Dijkstra",
    "Noor van Gelderen",
    "Teun Wolterink",
    "Ingrid Scholtens-Veldman",
    "Bram in 't Groen",
    "Lieke Oosterveld",
    "Jesse van den Brandhof",
    "Merel Bouwhuis-Lammers",
    "Stijn Kuipers",
    "Floor ten Brinke",
]

VORMEN = {
    "json": json_polis,
    "logfmt": logfmt_iban,
    "patient": patient_label,
    "voor": lambda n: f"Voor: {n}  Kerkstraat 3, 7411 AB Deventer",
    "aanspreekvorm-initialen": None,  # eigen vorm hieronder: initialen zonder punten
}


def _held_out_text(vorm: str, name: str) -> tuple[str, str]:
    if vorm == "aanspreekvorm-initialen":
        first, *rest = name.split(" ")
        target = f"{first[0]}M {' '.join(rest).upper()}"
        return f"Mevrouw {target}, Huisarts", target
    return VORMEN[vorm](name), name


def test_uitgehouden_koppeltekennamen_in_lopende_tekst(analyzer) -> None:
    """§4.1: voornaam + koppeltekenachternaam in de intakezin."""
    missed = []
    for name in HELD_OUT:
        first, *rest = name.split(" ")
        target = f"{first} {rest[-1]}-Overbeek" if "-" not in rest[-1] else f"{first} {rest[-1]}"
        if leaked(analyzer, intake(target), target):
            missed.append(target)
    assert len(missed) <= 1, missed


def test_uitgehouden_namen_in_kleine_letters(analyzer) -> None:
    """§4.4: dezelfde namen in kleine letters in een rommelsjabloon. ``merel``
    staat bewust niet in de lijst (een gangbaar woord) en mag de ene misser zijn."""
    missed = []
    for name in HELD_OUT:
        target = name.lower()
        if leaked(analyzer, getuige(target), target):
            missed.append(target)
    assert len(missed) <= 1, missed


def test_achternaam_die_een_woord_is_achter_een_lidwoord(analyzer) -> None:
    """``groot`` is in kleine letters een gangbaar woord, maar achter ``de``
    staat een achternaam (``lower_rescan.STOP_FACTOR``)."""
    assert leaked(analyzer, getuige("sanne de groot"), "sanne de groot") == ""


def test_uitgehouden_namen_bevatten_geen_canarypool() -> None:
    from shadowlab.canary.values import _FIRST_NAMES, _LAST_NAMES

    pool = set(_FIRST_NAMES) | set(_LAST_NAMES)
    for name in HELD_OUT:
        assert not pool & set(name.replace("-", " ").split()), name


@pytest.mark.parametrize("vorm", list(VORMEN))
def test_uitgehouden_namen(analyzer, vorm: str) -> None:
    missed = []
    for name in HELD_OUT:
        text, target = _held_out_text(vorm, name)
        if leaked(analyzer, text, target):
            missed.append(target)
    assert len(missed) <= 1, missed


# --- 3. Precisieremmen (§5.3) ------------------------------------------------


@pytest.mark.parametrize(
    "text, mag_niet_weg",
    [
        ('{"note": "teruggebeld", "author": "sys"}', "sys"),
        ('{"naam": "onbekend", "status": "open"}', "onbekend"),
        ('client="nieuw" status="open"', "nieuw"),
        ("Voor: 3 dagen innemen", "dagen"),
        ("Voor: Intensive care", "Intensive"),
        ("Voor: Huisarts", "Huisarts"),
        ("Mevrouw ABC, kamer 12", "ABC"),
        ("Graag contact met mevrouw over de uitslag.", "uitslag"),
        ("Bedankt voor: Cardiologie consult", "Cardiologie"),
        # §4.4: voornamen die ook een woord zijn, en een naam naast een zorgwoord.
        ("ben je er morgen of niet", "ben"),
        ("wil je bellen als het kan", "wil"),
        ("de roos in de tuin is mooi", "roos"),
        ("er is weinig hoop op herstel", "hoop"),
        ("sanne heeft koorts en hoofdpijn", "koorts"),
        ("controle bij daan, bloeddruk normaal", "bloeddruk"),
        ("Ilse in Zwolle", "Zwolle"),
        ("sanne zit in de tuin te lezen", "tuin"),
        ("afspraak op 3 jan 2024 verzet", "jan"),
        # §4.1: geen voornaam links van de koppeltekennaam.
        ("Cliënt Zwiersen-Molenkamp belde", "Cliënt"),
        ("Gisteren Zwiersen-Molenkamp gesproken", "Gisteren"),
    ],
)
def test_precisierem(analyzer, text: str, mag_niet_weg: str) -> None:
    """Alleen de nieuwe passes worden hier gemeten: wat spaCy zelf al deed
    (``3 dagen`` als DATE_TIME) is geen effect van deze wijziging."""
    nieuw = {
        field_rescan.RECOGNIZER_NAME,
        label_rescan.SALUTATION_RECOGNIZER_NAME,
        label_rescan.RECOGNIZER_NAME,
        lower_rescan.RECOGNIZER_NAME,
        name_extend.LEFT_RECOGNIZER_NAME,
    }
    for r in analyze_text(analyzer, text, None):
        if (r.recognition_metadata or {}).get("recognizer_name") in nieuw:
            assert mag_niet_weg not in text[r.start : r.end]


def test_veldwaarde_blijft_binnen_de_aanhalingstekens() -> None:
    text = 'client="Joris Brinkhorst" iban="X"'
    spans = [text[r.start : r.end] for r in field_rescan.rescan_fields(text, None, 0.4)]
    assert spans == ["Joris Brinkhorst"]


def test_knip_blijft_op_de_labels_van_03_12() -> None:
    """``line_trim`` maakt spans korter, een uitzondering op "lagen zijn
    additief". De nieuwe labels breiden die uitzondering niet stil uit."""
    assert label_rescan.TRIM_LABELS == (
        "verificatie door",
        "uitgevoerd door",
        "vastgelegd door",
        "gecontroleerd door",
        "ondertekend door",
        "behandelend arts",
        "behandelaar",
        "aanvrager",
        "verwijzer",
    )


# --- 4. Schakelaars (§5.4) ---------------------------------------------------


@pytest.mark.parametrize(
    "env, text, name",
    [
        ("PII_FIELD_RESCAN_ENABLED", logfmt_iban("Esmee de Vries"), "Esmee de Vries"),
        ("PII_SALUTATION_RESCAN_ENABLED", "Mevrouw HMT VEENHUIZEN, Huisarts", "VEENHUIZEN"),
        ("PII_LABEL_RESCAN_ENABLED", "Voor: Veenhuizen  Dorpsstraat 12", "Veenhuizen"),
        ("PII_LOWER_RESCAN_ENABLED", getuige("sanne sterrenburg"), "sanne sterrenburg"),
        ("PII_NAME_EXTEND_LEFT_ENABLED", intake("Esmee Zwiersen-Molenkamp"),
         "Esmee Zwiersen-Molenkamp"),
    ],
)
def test_pas_uit_geeft_de_blinde_vlek_terug(
    analyzer, monkeypatch: pytest.MonkeyPatch, env: str, text: str, name: str
) -> None:
    monkeypatch.setenv(env, "false")
    assert leaked(analyzer, text, name) != ""


def test_schakelaars_staan_standaard_aan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_FIELD_RESCAN_ENABLED", raising=False)
    monkeypatch.delenv("PII_SALUTATION_RESCAN_ENABLED", raising=False)
    monkeypatch.delenv("PII_LOWER_RESCAN_ENABLED", raising=False)
    monkeypatch.delenv("PII_NAME_EXTEND_LEFT_ENABLED", raising=False)
    assert field_rescan.field_rescan_enabled()
    assert label_rescan.salutation_rescan_enabled()
    assert lower_rescan.lower_rescan_enabled()
    assert name_extend.name_extend_left_enabled()


# --- 5. Laagprioriteit (§5.5) ------------------------------------------------


def test_nieuwe_recognizers_op_ner_prioriteit() -> None:
    assert field_rescan.RECOGNIZER_NAME in _NER_RECOGNIZERS
    assert label_rescan.SALUTATION_RECOGNIZER_NAME in _NER_RECOGNIZERS
    assert lower_rescan.RECOGNIZER_NAME in _NER_RECOGNIZERS
    assert name_extend.LEFT_RECOGNIZER_NAME in _NER_RECOGNIZERS


# --- 6. De voornamenlijst (§4.4 remmen 1 en 2, §9) ---------------------------


def test_dubbelzinnige_voornamen_staan_niet_in_de_lijst() -> None:
    """Rem 1: voornamen die ook een gangbaar woord zijn. De voorbeelden uit §4.4,
    behalve ``rob``: die is als woord in het corpus zeldzaam (§9.2)."""
    for woord in ("ben", "wil", "roos", "hoop", "mark", "bas", "jan", "merel"):
        assert not voornamen.is_voornaam(woord), woord


def test_woordbotsingen_staan_niet_in_de_lijst() -> None:
    botsingen = voornamen.VOORNAMEN_PATH.with_name("voornamen_woordbotsingen.txt")
    assert not set(botsingen.read_text(encoding="utf-8").split()) & voornamen.voornamen()


def test_lijst_klopt_met_zijn_metadata() -> None:
    import json

    meta = json.loads(
        voornamen.VOORNAMEN_PATH.with_name("voornamen.meta.json").read_text(encoding="utf-8")
    )
    assert meta["namen"] == len(voornamen.voornamen()) > 2000
    assert meta["drempel_nl"] == 3 and meta["drempel_be"] == 20  # besluit 05-12-2026


@pytest.mark.parametrize(
    "module", ["app/voornamen.py", "app/lower_rescan.py", "app/name_extend.py",
               "scripts/voornamen_verversen.py"]
)
def test_lijst_is_onafhankelijk_van_de_canary(module: str) -> None:
    """Rem 2: anders meet de canary zijn eigen vocabulaire (``learnings`` §1.4)."""
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / module).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+shadowlab", source, re.MULTILINE)
