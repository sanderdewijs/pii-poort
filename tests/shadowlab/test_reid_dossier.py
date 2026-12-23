"""Guardtests voor de dossiergenerator van de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §3, stap 2. Puur: geen model,
geen echte data, geen redactor in de lus.
"""

from __future__ import annotations

from shadowlab.reid.dossier import genereer_dossiers
from shadowlab.reid.populatie import QUASI_VELDEN, anonimiteitsset, genereer_populatie


def test_dossiers_zijn_reproduceerbaar_op_de_seed():
    pop = genereer_populatie(30, seed=3)
    a = genereer_dossiers(pop, seed=9)
    b = genereer_dossiers(pop, seed=9)
    assert a == b
    assert genereer_dossiers(pop, seed=10) != a  # andere seed → andere namen/vorm


def test_elk_dossier_hoort_bij_zijn_persoon():
    pop = genereer_populatie(20, seed=1)
    dossiers = genereer_dossiers(pop, seed=1)
    assert [d.persoon_id for d in dossiers] == [p.id for p in pop]
    for persoon, dossier in zip(pop, dossiers, strict=True):
        assert dossier.quasi["geboortejaar"] == str(persoon.geboortejaar)
        assert dossier.quasi["regio"] == persoon.regio
        assert dossier.quasi["beroep"] == persoon.beroep
        assert dossier.quasi["aandoening"] == persoon.aandoening


def test_de_quasi_surfaces_staan_letterlijk_in_de_tekst():
    # Anders zou het residuele profiel na redactie niet aanwezig zijn en meet
    # de meetlat iets wat er niet staat.
    pop = genereer_populatie(40, seed=5)
    for dossier in genereer_dossiers(pop, seed=5):
        for veld in QUASI_VELDEN:
            assert dossier.quasi[veld] in dossier.tekst


def test_de_directe_identifier_staat_in_de_tekst_en_is_apart_gemarkeerd():
    # De naam moet in de tekst staan (de redactor moet iets te verwijderen
    # hebben) en apart geregistreerd zijn als grondwaarheid voor vraag A/redactie.
    pop = genereer_populatie(40, seed=2)
    for dossier in genereer_dossiers(pop, seed=2):
        naam = dossier.directe["PERSON"]
        assert naam and naam in dossier.tekst


def test_meer_dan_een_sjabloon_wordt_gebruikt():
    # Eén vaste formulering zou de meetlat op één patroon laten leunen.
    pop = genereer_populatie(60, seed=4)
    dossiers = genereer_dossiers(pop, seed=4)
    beginnen = {d.tekst.split(" ")[0] for d in dossiers}
    assert len(beginnen) >= 2


def test_de_k_uit_de_populatie_hoort_bij_de_dossiers():
    # De brug naar de meetlat: het profiel in het dossier is exact het profiel
    # waarop anonimiteitsset de echte k berekent.
    pop = genereer_populatie(50, seed=8)
    ks = anonimiteitsset(pop, QUASI_VELDEN)
    for persoon, dossier in zip(pop, genereer_dossiers(pop, seed=8), strict=True):
        profiel = tuple(dossier.quasi[veld] for veld in QUASI_VELDEN)
        assert profiel == tuple(str(getattr(persoon, veld)) for veld in QUASI_VELDEN)
        assert ks[persoon.id] >= 1
