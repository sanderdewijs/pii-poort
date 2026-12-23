"""Guardtests voor het herleidbaarheidsveld op een verdict.

De afspraak uit de perioderapportage: vraag A telt
directe/zwakke identifier-lekken, en het bewust behouden ``quasi``-oppervlak
(datum, locatie, ...) en ruis (``geen``) tellen daar niet in mee. Zonder deze
guard drift het rapport stil terug naar ``residual_count`` — de telling die door
datums wordt gedomineerd.
"""

from __future__ import annotations

import pytest

from shadowlab.review import (
    HERLEIDBAARHEID,
    _normalize_verdict,  # noqa: PLC2701 — bewust de intern getoetst
    herleidbaarheid_default,
    herleidbaarheid_toegestaan,
    herleidbaarheid_twijfel,
    herzie_items,
    is_derde_naam,
    is_directe_lek,
)


def _verdict(**overrides):
    row = {
        "batch_id": "b",
        "request_id": "r",
        "target": "residual",
        "span": [0, 5],
        "type": "PERSON",
        "verdict": "lek",
        "reviewer": "test",
    }
    row.update(overrides)
    return row


def test_rol_alleen_bij_een_lek_en_alleen_bekende_waarden():
    assert _normalize_verdict(_verdict(herleidbaarheid="zwak", rol="derde"))["rol"] == "derde"
    assert _normalize_verdict(_verdict())["rol"] is None
    with pytest.raises(ValueError, match="rol hoort alleen bij een lek"):
        _normalize_verdict(_verdict(verdict="vals_alarm", rol="derde"))
    with pytest.raises(ValueError, match="onbekende rol"):
        _normalize_verdict(_verdict(rol="partner"))


def test_naam_van_derde_is_geen_directe_lek():
    assert not is_directe_lek(_verdict(herleidbaarheid="zwak", rol="derde"))
    assert is_derde_naam(_verdict(herleidbaarheid="zwak", rol="derde"))
    assert is_directe_lek(_verdict(herleidbaarheid="zwak", rol="cliënt"))
    assert is_directe_lek(_verdict(herleidbaarheid="zwak"))  # zonder rol: conservatief


def test_twijfel_vraagt_om_een_rol_bij_een_naamlek():
    assert "rol" in herleidbaarheid_twijfel(_verdict(herleidbaarheid="zwak"))
    assert herleidbaarheid_twijfel(_verdict(herleidbaarheid="zwak", rol="derde")) is None
    # Oude regels zonder herleidbaarheid hebben geen findings meer om te herzien.
    assert herleidbaarheid_twijfel(_verdict()) is None


def test_precies_vier_waarden():
    assert {"direct", "zwak", "quasi", "geen"} == HERLEIDBAARHEID


def test_default_map_suggereert_maar_laat_person_aan_de_mens():
    assert herleidbaarheid_default("NL_BSN") == "direct"
    assert herleidbaarheid_default("DATE_TIME") == "quasi"
    assert herleidbaarheid_default("PERSON") is None
    assert herleidbaarheid_default(None) is None


def test_normalize_accepteert_geldige_waarde():
    out = _normalize_verdict(_verdict(type="DATE_TIME", herleidbaarheid="quasi"))
    assert out["herleidbaarheid"] == "quasi"


def test_normalize_weigert_onbekende_waarde_luid():
    with pytest.raises(ValueError):
        _normalize_verdict(_verdict(herleidbaarheid="misschien"))


def test_normalize_zonder_veld_is_none():
    assert _normalize_verdict(_verdict())["herleidbaarheid"] is None


def test_datum_residual_telt_niet_mee_voor_vraag_a():
    # De §7-regressie: een DATE_TIME-residual mag nooit in de directe-lek-teller.
    assert is_directe_lek(_verdict(type="DATE_TIME", herleidbaarheid="quasi")) is False
    # Ook zonder expliciet oordeel niet, want het type valt buiten REDACTED_TYPES.
    assert is_directe_lek(_verdict(type="DATE_TIME")) is False


def test_directe_en_zwakke_identifiers_tellen_mee():
    assert is_directe_lek(_verdict(type="NL_BSN")) is True          # type-terugval
    assert is_directe_lek(_verdict(type="PERSON")) is True          # ongelabelde naam
    assert is_directe_lek(_verdict(type="PERSON", herleidbaarheid="zwak")) is True


def test_expliciet_geen_en_niet_lek_tellen_niet_mee():
    assert is_directe_lek(_verdict(herleidbaarheid="geen")) is False
    assert is_directe_lek(_verdict(verdict="vals_alarm")) is False


# --- guard: de vier waarden zijn twee paren, geen schaal ---------------------


def test_vals_alarm_is_nooit_een_identificator():
    # De oude fout: `zwak` op een datum of beroep, `direct` op een rol.
    for h in ("direct", "zwak"):
        with pytest.raises(ValueError, match="past niet"):
            _normalize_verdict(
                _verdict(verdict="vals_alarm", type="DATE_TIME", herleidbaarheid=h)
            )
    for h in ("quasi", "geen"):
        out = _normalize_verdict(_verdict(verdict="vals_alarm", herleidbaarheid=h))
        assert out["herleidbaarheid"] == h


def test_lek_op_naam_kan_niet_quasi_zijn():
    # Anders verdwijnt een bevestigd naamlek stil uit vraag A.
    for h in ("quasi", "geen"):
        with pytest.raises(ValueError, match="past niet"):
            _normalize_verdict(_verdict(type="PERSON", herleidbaarheid=h))
    assert _normalize_verdict(_verdict(type="PERSON", herleidbaarheid="zwak"))


def test_lek_buiten_scope_blijft_open():
    # Het detectortype is geen grondwaarheid: een naam kan als LOCATION komen.
    assert herleidbaarheid_toegestaan("lek", "LOCATION") == HERLEIDBAARHEID
    assert herleidbaarheid_toegestaan("onduidelijk", "PERSON") == HERLEIDBAARHEID


def test_twijfel_vindt_oude_tegenstrijdigheden_en_de_datum_als_ruis():
    assert herleidbaarheid_twijfel(
        _verdict(verdict="vals_alarm", type="DATE_TIME", herleidbaarheid="zwak")
    )
    assert herleidbaarheid_twijfel(_verdict(type="PERSON", herleidbaarheid="quasi"))
    assert herleidbaarheid_twijfel(
        _verdict(verdict="vals_alarm", type="DATE_TIME",
                 category="niet-herleidbare datum", herleidbaarheid="geen")
    )
    assert herleidbaarheid_twijfel(
        _verdict(verdict="vals_alarm", type="DATE_TIME",
                 category="niet-herleidbare datum", herleidbaarheid="quasi")
    ) is None
    assert herleidbaarheid_twijfel(_verdict()) is None  # geen oordeel, geen twijfel


def test_herzie_items_neemt_alleen_het_laatste_oordeel():
    finding = {"request_id": "r", "kind": "residual", "start": 0, "end": 5,
               "type": "PERSON", "layer": "gliner", "score": 0.9, "snippet": "Anne"}
    fout = _verdict(type="PERSON", herleidbaarheid="quasi", reviewed_at="2026-10-02")
    items = herzie_items([finding], [fout], batch_id="b")
    assert len(items) == 1
    assert items[0]["vorig_oordeel"] == {
        "verdict": "lek", "category": None, "herleidbaarheid": "quasi"
    }
    goed = _verdict(type="PERSON", herleidbaarheid="zwak", rol="cliënt", reviewed_at="2026-10-15")
    assert herzie_items([finding], [fout, goed], batch_id="b") == []


def test_suggestie_volgt_de_categorie_niet_het_type():
    # Een ziektenaam die als PERSON binnenkwam is een aandoening: quasi, geen ruis.
    from shadowlab.review import herleidbaarheid_suggestie

    assert herleidbaarheid_suggestie("vals_alarm", "PERSON", "ziektenaam/afkorting") == "quasi"
    assert herleidbaarheid_suggestie("vals_alarm", "PERSON", "beroep/rol") == "quasi"
    assert herleidbaarheid_suggestie("vals_alarm", "PERSON", "typewoord zonder waarde") == "geen"
    assert herleidbaarheid_suggestie("vals_alarm", "DATE_TIME", None) == "quasi"
    assert herleidbaarheid_suggestie("lek", "NL_BSN", None) == "direct"
    assert herleidbaarheid_suggestie("lek", "PERSON", None) is None


def test_quasi_categorieen_bestaan_in_het_menu():
    # Guard tegen drift: een hernoemde categorie zou stil op `geen` terugvallen.
    from shadowlab.review import FP_CATEGORIES, QUASI_CATEGORIEEN

    assert set(FP_CATEGORIES) >= QUASI_CATEGORIEEN


# --- Besluit 05-12-2026: losse initialen zijn geen lek ------------------------


def test_losse_initialen_zijn_nooit_een_lek():
    """Initialen zonder achternaam herleiden niet tot een persoon (besluit 05-12).

    De guard zit bij het schrijven, niet pas in de telling: een ``lek`` op losse
    initialen zou vraag A ophogen met iets dat volgens het besluit geen lek is.
    """
    from shadowlab.review import LOSSE_INITIALEN

    with pytest.raises(ValueError, match="besluit 05-12"):
        _normalize_verdict(
            _verdict(category=LOSSE_INITIALEN, herleidbaarheid="zwak", rol="derde")
        )


def test_losse_initialen_als_vals_alarm_suggereert_geen():
    """Het correcte oordeel gaat door, en de suggestie achter Enter is ``geen``."""
    from shadowlab.review import LOSSE_INITIALEN, herleidbaarheid_suggestie

    row = _normalize_verdict(
        _verdict(verdict="vals_alarm", category=LOSSE_INITIALEN, herleidbaarheid="geen")
    )
    assert row["verdict"] == "vals_alarm"
    assert herleidbaarheid_suggestie("vals_alarm", "PERSON", LOSSE_INITIALEN) == "geen"


def test_initialen_met_achternaam_blijven_een_lek():
    """``W.V. Williamson`` is een naam. Het besluit raakt alleen initialen zonder
    achternaam, dus een lek zonder die categorie blijft gewoon toegestaan."""
    row = _normalize_verdict(_verdict(herleidbaarheid="zwak", rol="derde"))
    assert row["verdict"] == "lek"


def test_twijfel_vraagt_bij_oude_categorie_initialen_naar_de_achternaam():
    """Oudere voorstellen gebruikten ``initialen`` als categorie op een ``lek``.
    Die regels worden niet geweigerd (er kan een achternaam bij staan), maar wel
    ter herziening gemeld."""
    reden = herleidbaarheid_twijfel(
        _verdict(category="initialen", herleidbaarheid="zwak", rol="derde")
    )
    assert reden is not None and "losse initialen" in reden


def test_losse_initialen_staat_achteraan_in_het_menu():
    """Achteraan toegevoegd, zodat de nummers die een reviewer kent niet
    verschuiven (``_category_by_number``)."""
    from shadowlab.review import FP_CATEGORIES, LOSSE_INITIALEN

    assert FP_CATEGORIES[-1] == LOSSE_INITIALEN
