"""Guardtests voor de eerste bouwsteen van de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §4. Pure delen: generator,
k-telling, score en kalibratie — geen model, geen echte data.
"""

from __future__ import annotations

from shadowlab.reid.populatie import (
    Persoon,
    anonimiteitsset,
    genereer_populatie,
    k_verdeling,
)
from shadowlab.reid.score import kalibratie, score_reid


def test_populatie_is_reproduceerbaar_op_de_seed():
    a = genereer_populatie(200, seed=7)
    b = genereer_populatie(200, seed=7)
    assert a == b
    anders = genereer_populatie(200, seed=8)
    assert a != anders  # een andere seed geeft een andere populatie


def test_ids_zijn_oplopend_en_uniek():
    pop = genereer_populatie(50, seed=1)
    assert [p.id for p in pop] == list(range(50))


def test_anonimiteitsset_telt_gedeelde_profielen():
    # Twee identieke profielen (k=2) en één uniek (k=1), met handmatige personen
    # zodat de waarheid buiten de generator om vaststaat.
    pop = [
        Persoon(0, 1980, "Utrecht", "kok", "migraine"),
        Persoon(1, 1980, "Utrecht", "kok", "migraine"),
        Persoon(2, 1980, "Utrecht", "kok", "COPD"),
    ]
    ks = anonimiteitsset(pop)
    assert ks == {0: 2, 1: 2, 2: 1}


def test_anonimiteitsset_stijgt_als_er_minder_velden_overblijven():
    # Strengere redactie = minder velden = hogere k (minder herleidbaar).
    pop = [
        Persoon(0, 1980, "Utrecht", "kok", "migraine"),
        Persoon(1, 1980, "Utrecht", "kok", "COPD"),
    ]
    vol = anonimiteitsset(pop)  # verschillen op aandoening → beide uniek
    assert vol == {0: 1, 1: 1}
    zonder_aandoening = anonimiteitsset(pop, velden=("geboortejaar", "regio", "beroep"))
    assert zonder_aandoening == {0: 2, 1: 2}


def test_k_verdeling_rekent_aandelen():
    ks = [1, 1, 3, 8, 20]
    v = k_verdeling(ks)
    assert v["k=1"] == 2 / 5
    assert v["k<=5"] == 3 / 5
    assert v["k<=10"] == 4 / 5


def test_k_verdeling_leeg_is_leeg():
    assert k_verdeling([]) == {}


def test_score_reid_precisie_en_recall():
    waarheid = {0: 100, 1: 101, 2: 102, 3: 103}
    gokken = {
        0: 100,   # raak
        1: 999,   # mis
        2: None,  # afgezien
        3: 103,   # raak
    }
    r = score_reid(gokken, waarheid)
    assert r["dossiers"] == 4
    assert r["pogingen"] == 3       # dossier 2 telt niet als poging
    assert r["raak"] == 2
    assert r["precisie"] == 2 / 3   # van de pogingen
    assert r["recall"] == 2 / 4     # van alle dossiers


def test_score_reid_zonder_pogingen_is_precisie_none():
    r = score_reid({0: None}, {0: 5})
    assert r["pogingen"] == 0
    assert r["precisie"] is None
    assert r["recall"] == 0.0


def test_kalibratie_op_de_herleidbaar_grens():
    # (geschatte_k, echte_k) op drempel 5: herleidbaar = k<=5
    paren = [
        (1, 1),   # beide herleidbaar → eens
        (8, 3),   # model zegt veilig, echt herleidbaar → oneens
        (20, 40), # beide veilig → eens
        (2, 2),   # beide herleidbaar → eens
    ]
    k = kalibratie(paren, drempel=5)
    assert k["n"] == 4
    assert k["echt_herleidbaar"] == 3
    assert k["geschat_herleidbaar"] == 2
    assert k["eens"] == 3
    assert k["overeenstemming"] == 3 / 4
