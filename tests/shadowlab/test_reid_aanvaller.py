"""Guardtests voor de aanvaller-laag van de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.4 / §3 stap 4. Puur: geen
model, geen echte data. De aanvaller is een stand-in; de model-CLI-adapter wordt
hier niet aangeroepen.
"""

from __future__ import annotations

from shadowlab.reid.aanvaller import (
    SYNTHETISCH_MARKERING,
    Gok,
    bouw_prompt,
    combineer_worst_case,
    meet_herleidbaarheid,
    parse_antwoord,
)
from shadowlab.reid.dossier import genereer_dossiers
from shadowlab.reid.populatie import QUASI_VELDEN, Persoon
from shadowlab.reid.redactie import redigeer_dossiers

_POP = [
    Persoon(0, 1980, "Utrecht", "kok", "migraine"),
    Persoon(1, 1991, "Groningen", "lasser", "COPD"),
]


def _naam_weg(namen):
    def fn(tekst):
        for n in namen:
            tekst = tekst.replace(n, "###")
        return tekst
    return fn


def _geredigeerd():
    dossiers = genereer_dossiers(_POP, seed=1)
    namen = {d.directe["PERSON"] for d in dossiers}
    return dossiers, redigeer_dossiers(dossiers, _naam_weg(namen))


# ---- prompt --------------------------------------------------------------

def test_prompt_bevat_tekst_kandidaten_en_geeft_het_antwoord_niet_weg():
    dossiers, ger = _geredigeerd()
    kandidaten = [(p.id, p.profiel(QUASI_VELDEN)) for p in _POP]
    prompts = [
        bouw_prompt(gd.tekst, "zorgcliënt, grove demografie", kandidaten) for gd in ger
    ]
    prompt = prompts[0]
    assert prompt.startswith(SYNTHETISCH_MARKERING)
    assert "Achtergrondkennis: zorgcliënt" in prompt
    assert ger[0].tekst in prompt                          # de geredigeerde tekst, niet het origineel
    assert dossiers[0].directe["PERSON"] not in prompt     # de naam is weg
    assert "migraine" in prompt and "COPD" in prompt      # alle kandidaten staan erin
    assert "- 0:" in prompt and "- 1:" in prompt
    # Het antwoord niet weggeven: alles vanaf de kandidatenlijst hangt niet af
    # van wiens dossier het is. Een markering bij de juiste kandidaat, of een
    # andere volgorde per dossier, zou hier verschil geven.
    staarten = {p[p.index("Kandidaten"):] for p in prompts}
    assert len(prompts) == 2 and len(staarten) == 1


# ---- parser --------------------------------------------------------------

def test_parser_leest_nette_json():
    g = parse_antwoord('{"persoon_id": 3, "geschatte_k": 1}')
    assert g == Gok(3, 1)


def test_parser_vindt_json_tussen_proza():
    ruw = 'Op basis van de kenmerken:\n{"persoon_id": 0, "geschatte_k": 2}\nDat is mijn inschatting.'
    assert parse_antwoord(ruw) == Gok(0, 2)


def test_parser_null_en_onzin_worden_leeg():
    assert parse_antwoord('{"persoon_id": null, "geschatte_k": 5}') == Gok(None, 5)
    assert parse_antwoord("geen idee, sorry") == Gok(None, None)
    assert parse_antwoord("") == Gok(None, None)
    assert parse_antwoord('{"persoon_id": "twee"}') == Gok(None, None)


def test_parser_weigert_bool_als_getal():
    # json true is een bool; dat is geen kandidaat-id.
    assert parse_antwoord('{"persoon_id": true, "geschatte_k": 1}') == Gok(None, 1)


# ---- orchestratie --------------------------------------------------------

def test_meet_herleidbaarheid_scoort_een_perfecte_aanvaller():
    _, ger = _geredigeerd()

    def perfect(prompt: str) -> Gok:
        # Leidt de juiste kandidaat af uit de aandoening in de prompt (stand-in
        # voor een model dat het profiel matcht). Niet de echte modelroute.
        pid = 0 if "migraine" in prompt.split("Kandidaten")[0] else 1
        return Gok(pid, 1)

    res = meet_herleidbaarheid(_POP, ger, "zorgcliënt", perfect)
    assert res["score"]["recall"] == 1.0
    assert res["score"]["precisie"] == 1.0
    assert res["k_verdeling"]["k=1"] == 1.0  # beide uniek op het volledige profiel


def test_meet_herleidbaarheid_met_afziende_aanvaller():
    _, ger = _geredigeerd()
    res = meet_herleidbaarheid(_POP, ger, "geen", lambda p: Gok(None, None))
    assert res["score"]["pogingen"] == 0
    assert res["score"]["recall"] == 0.0
    assert res["kalibratie"] is None  # geen geschatte k → niets te ijken


# ---- worst-case over meerdere modellen -----------------------------------

def test_worst_case_herleidt_zodra_een_model_raak_heeft():
    waarheid = {0: 0, 1: 1, 2: 2}
    per_model = {
        "claude": {0: 0, 1: 999, 2: None},   # alleen 0 raak
        "grok": {0: None, 1: 1, 2: 999},     # alleen 1 raak
        "codex": {0: 999, 1: None, 2: None}, # niets raak
    }
    wc = combineer_worst_case(per_model, waarheid)
    assert wc["dossiers"] == 3
    assert wc["herleid_door_minstens_een"] == 2   # 0 (claude) en 1 (grok); 2 door niemand
    assert wc["worst_case_recall"] == 2 / 3
    assert wc["modellen"] == ["claude", "codex", "grok"]
