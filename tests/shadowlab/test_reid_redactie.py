"""Guardtests voor de redactiestap van de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §3, stap 3. Puur: geen echte
redactor, geen presidio, geen echte data. De redactie is een geïnjecteerde
stand-in, zodat de overlevings- en k-logica los van de service getoetst wordt.
"""

from __future__ import annotations

import re

import pytest

from shadowlab.reid.dossier import genereer_dossiers
from shadowlab.reid.populatie import QUASI_VELDEN, Persoon
from shadowlab.reid.redactie import (
    beoordeel_redactie,
    redigeer_dossiers,
    residuele_k,
)

# Twee personen die alles delen behalve het geboortejaar: met het jaar erbij is
# elk uniek (k=1), zonder het jaar delen ze het profiel (k=2). Zo koppelt de
# test de redactie-overleving hard aan de k.
_POP = [
    Persoon(0, 1980, "Utrecht", "kok", "migraine"),
    Persoon(1, 1991, "Utrecht", "kok", "migraine"),
]


def _naam_weg(namen):
    def fn(tekst: str) -> str:
        for naam in namen:
            tekst = tekst.replace(naam, "###")
        return tekst
    return fn


def _naam_en_jaar_weg(namen):
    naam_fn = _naam_weg(namen)
    def fn(tekst: str) -> str:
        return re.sub(r"\d{4}", "####", naam_fn(tekst))
    return fn


def test_naam_weg_laat_het_hele_quasi_profiel_staan():
    dossiers = genereer_dossiers(_POP, seed=1)
    namen = {d.directe["PERSON"] for d in dossiers}
    ger = redigeer_dossiers(dossiers, _naam_weg(namen))
    for gd in ger:
        assert gd.overgebleven_velden == QUASI_VELDEN
        assert gd.verwijderde_velden == ()
        assert gd.directe_verwijderd["PERSON"] is True


def test_niet_verwijderde_naam_is_een_lek_signaal():
    dossiers = genereer_dossiers(_POP, seed=1)
    ger = redigeer_dossiers(dossiers, lambda t: t)  # redactor doet niets
    assert all(gd.directe_verwijderd["PERSON"] is False for gd in ger)


def test_jaar_weg_verkleint_het_profiel_en_verhoogt_de_k():
    dossiers = genereer_dossiers(_POP, seed=1)
    namen = {d.directe["PERSON"] for d in dossiers}

    # Naam weg, jaar blijft: elk profiel uniek → k = 1.
    behoud_jaar = redigeer_dossiers(dossiers, _naam_weg(namen))
    assert residuele_k(_POP, behoud_jaar) == {0: 1, 1: 1}

    # Naam én jaar weg: geboortejaar valt uit het profiel, de rest is gedeeld → k = 2.
    zonder_jaar = redigeer_dossiers(dossiers, _naam_en_jaar_weg(namen))
    for gd in zonder_jaar:
        assert "geboortejaar" in gd.verwijderde_velden
    assert residuele_k(_POP, zonder_jaar) == {0: 2, 1: 2}


def test_alles_weg_geeft_k_gelijk_aan_de_populatie():
    dossiers = genereer_dossiers(_POP, seed=1)
    leeg = redigeer_dossiers(dossiers, lambda t: "#" * 20)  # niets overleeft
    for gd in leeg:
        assert gd.overgebleven_velden == ()
    assert residuele_k(_POP, leeg) == {0: 2, 1: 2}  # leeg profiel = iedereen deelt het


def test_beoordeel_redactie_op_een_handmatig_geval():
    (dossier,) = genereer_dossiers([Persoon(9, 1975, "Zeeland", "kok", "COPD")], seed=2)
    # Geredigeerde tekst waarin naam en regio weg zijn, jaar/beroep/aandoening blijven.
    ger_tekst = dossier.tekst.replace(dossier.directe["PERSON"], "###").replace("Zeeland", "###")
    gd = beoordeel_redactie(dossier, ger_tekst)
    assert set(gd.overgebleven_velden) == {"geboortejaar", "beroep", "aandoening"}
    assert gd.verwijderde_velden == ("regio",)
    assert gd.directe_verwijderd["PERSON"] is True


def test_standaard_redactor_raakt_de_productievault_niet(tmp_path, monkeypatch):
    # Op de VPS wijst VAULT_DB_PATH naar de vault met echte persoonsgegevens.
    # De meting moet een eigen wegwerpvault gebruiken, ook als de omgeving er
    # een aanwijst en zonder PII_MASTER_KEY (herleidbaarheidsmeting-ontwerp §3).
    pytest.importorskip("presidio_analyzer")
    from shadowlab.reid.redactie import standaard_redactor

    productie = tmp_path / "productie" / "vault.db"
    monkeypatch.setenv("VAULT_DB_PATH", str(productie))
    monkeypatch.delenv("PII_MASTER_KEY", raising=False)
    wegwerp = tmp_path / "wegwerp.db"
    redact = standaard_redactor(vault_db=wegwerp)
    uit = redact("Mevrouw Jansen belde op 0612345678 over haar klachten.")
    assert "0612345678" not in uit
    assert not productie.exists() and not productie.parent.exists()
    assert wegwerp.exists()


@pytest.mark.parametrize("rdt", ["false", "true"])
def test_standaard_redactor_meldt_het_regime_dat_hij_draait(tmp_path, monkeypatch, rdt):
    # Het gemelde regime moet kloppen met wat de redactor met een datum doet:
    # uit = de datum blijft volledig staan, aan = hij verdwijnt.
    pytest.importorskip("presidio_analyzer")
    from shadowlab.reid.redactie import standaard_redactor

    monkeypatch.setenv("REDACT_DATE_TIME", rdt)
    redact = standaard_redactor(vault_db=tmp_path / "v.db")
    assert redact.regime["redact_date_time"] is (rdt == "true")
    assert redact.regime["datumoperator"] == "geen"
    uit = redact("De klachten begonnen op 12 maart 2019 na een val.")
    assert ("12 maart 2019" in uit) is (rdt == "false")


def test_expliciet_regime_wint_van_de_omgeving(tmp_path, monkeypatch):
    # .env zette lokaal REDACT_DATE_TIME=true; de expliciete keuze moet winnen
    # en de omgeving daarna onaangeroerd laten.
    pytest.importorskip("presidio_analyzer")
    from shadowlab.reid.redactie import standaard_redactor

    monkeypatch.setenv("REDACT_DATE_TIME", "true")
    redact = standaard_redactor(redact_date_time=False, vault_db=tmp_path / "v.db")
    assert redact.regime["redact_date_time"] is False
    assert "12 maart 2019" in redact("De klachten begonnen op 12 maart 2019.")
    import os
    assert os.environ["REDACT_DATE_TIME"] == "true"


def test_regime_bevat_drempel_en_rescans_zoals_ze_draaien(tmp_path, monkeypatch):
    # Drempel en rescans bepalen mee wat er geredigeerd wordt. Het record moet
    # ze melden zoals de redactor ze gebruikt, niet zoals de code-default zegt.
    pytest.importorskip("presidio_analyzer")
    from shadowlab.reid.redactie import standaard_redactor

    monkeypatch.setenv("PII_SCORE_THRESHOLD", "0.55")
    monkeypatch.setenv("PII_NAME_EXTEND_ENABLED", "false")
    monkeypatch.setenv("PII_CAPS_RESCAN_ENABLED", "true")
    redact = standaard_redactor(redact_date_time=False, vault_db=tmp_path / "v.db")
    assert redact.regime["score_threshold"] == 0.55
    assert redact.regime["name_extend"] is False
    assert redact.regime["caps_rescan"] is True
    assert {"initials_rescan", "urldecode_rescan"} <= set(redact.regime)


def test_schakelaar_die_tijdens_de_meting_omgaat_is_een_harde_fout(tmp_path, monkeypatch):
    # Een regime dat halverwege onwaar wordt, mag niet stil in het record belanden.
    pytest.importorskip("presidio_analyzer")
    from shadowlab.reid.redactie import standaard_redactor

    monkeypatch.setenv("PII_INITIALS_RESCAN_ENABLED", "true")
    redact = standaard_redactor(redact_date_time=False, vault_db=tmp_path / "v.db")
    redact("Een eerste synthetische zin.")
    monkeypatch.setenv("PII_INITIALS_RESCAN_ENABLED", "false")
    with pytest.raises(RuntimeError, match="veranderden tijdens de meting"):
        redact("Een tweede synthetische zin.")


def test_drempel_wordt_vastgezet_bij_het_opbouwen(tmp_path, monkeypatch):
    # Een latere wijziging van PII_SCORE_THRESHOLD mag de lopende meting niet
    # raken: de redactor gebruikt de drempel die hij meldt.
    pytest.importorskip("presidio_analyzer")
    import app.analyzer as analyzer_mod
    from shadowlab.reid import redactie

    gezien = []
    echt = analyzer_mod.analyze_text

    def spion(analyzer, tekst, entities, threshold=None):
        gezien.append(threshold)
        return echt(analyzer, tekst, entities, threshold=threshold)

    # Vóór het opbouwen: de redactor importeert analyze_text dan.
    monkeypatch.setattr(analyzer_mod, "analyze_text", spion)
    monkeypatch.setenv("PII_SCORE_THRESHOLD", "0.5")
    redact = redactie.standaard_redactor(redact_date_time=False, vault_db=tmp_path / "v.db")
    monkeypatch.setenv("PII_SCORE_THRESHOLD", "0.9")
    redact("Mevrouw Jansen belde.")
    assert gezien == [0.5] and redact.regime["score_threshold"] == 0.5
