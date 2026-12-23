"""Tests voor de initialen-herscan.

De eenheidstests onderaan draaien zonder spaCy; de integratietests laden het
model en gaan via het echte servicepad, net als ``test_caps_rescan.py``.
"""

from __future__ import annotations

import pytest

from app.caps_rescan import CAPS_DENYLIST
from app.initials_rescan import (
    FIRST_NAME_BY_LENGTH,
    INITIALS_DENYLIST,
    find_initials_runs,
    initials_rescan_enabled,
    normalize_initials,
)

# --- reeksdetectie --------------------------------------------------------


def test_vindt_twee_initialen_met_achternaam() -> None:
    text = "Betreft: W.V. Williamson, geb. 14-03-1968"

    runs = find_initials_runs(text)

    assert len(runs) == 1
    run_start, run_end, ini_start, ini_end = runs[0]
    assert text[run_start:run_end] == "W.V. Williamson"
    assert text[ini_start:ini_end] == "W.V."


def test_vindt_een_initiaal_met_tussenvoegsel() -> None:
    text = "Aanwezig: J. van der Wildeboer"

    runs = find_initials_runs(text)

    assert len(runs) == 1
    run_start, run_end, _, _ = runs[0]
    assert text[run_start:run_end] == "J. van der Wildeboer"


def test_scheidende_spatie_valt_buiten_de_vervanging() -> None:
    """De spatie tussen initialen en achternaam mag niet mee genormaliseerd
    worden; anders verschuift de naam en klopt de vervangingslengte niet."""
    text = "Betreft: A. J. Zwiersen"

    _, _, ini_start, ini_end = find_initials_runs(text)[0]

    assert text[ini_start:ini_end] == "A. J."
    assert text[ini_end] == " "


def test_afkortingen_tellen_niet_mee() -> None:
    """``I.V. Toediening`` heeft de vorm van initialen maar is er geen."""
    assert find_initials_runs("I.V. Toediening gestart om 14:00") == []
    assert find_initials_runs("T.A.V. Zwiersen") == []


def test_genummerde_kop_telt_niet_mee() -> None:
    """``A. Voorgeschiedenis`` is een lijstletter, geen naam."""
    assert find_initials_runs("A. Voorgeschiedenis\nB. Conclusie") == []


def test_aanhef_zonder_punten_telt_niet_mee() -> None:
    """``Dhr. Zwiersen`` is geen initiaal — meerdere letters voor de punt."""
    assert find_initials_runs("Dhr. Zwiersen belde vanochtend") == []


def test_kleine_letters_tellen_niet_mee() -> None:
    assert find_initials_runs("zie o.a. het dossier van vorig jaar") == []


# --- normalisatie ---------------------------------------------------------


def test_normalisatie_behoudt_de_lengte() -> None:
    text = "Betreft: W.V. Williamson, geb. 14-03-1968"

    normalized = normalize_initials(text, find_initials_runs(text))

    assert normalized is not None
    assert len(normalized) == len(text)
    assert "Anna Williamson" in normalized
    assert normalized.endswith(", geb. 14-03-1968")


def test_normalisatie_laat_tekst_buiten_de_reeks_ongemoeid() -> None:
    text = "neurologische problematiek\nBetreft: W.V. Williamson\nPagina 2 / 2"

    normalized = normalize_initials(text, find_initials_runs(text))

    assert normalized is not None
    assert normalized.startswith("neurologische problematiek\n")
    assert normalized.endswith("\nPagina 2 / 2")


def test_elke_vervangende_voornaam_heeft_de_beloofde_lengte() -> None:
    """De tabel is de enige garantie dat offsets blijven kloppen."""
    for width, name in FIRST_NAME_BY_LENGTH.items():
        assert len(name) == width, f"{name!r} is geen {width} tekens"


def test_onbekende_breedte_slaat_de_herscan_over() -> None:
    """Liever geen herscan dan verschoven offsets."""
    text = "Betreft: A.B.C.D.E.F. Zwiersen"
    runs = [(0, len(text), 9, 9 + 30)]  # breedte buiten de tabel

    assert normalize_initials(text, runs) is None


# --- denylists ------------------------------------------------------------


def test_denylist_bevat_geen_dubbele_werkelijkheid() -> None:
    """De briefwendingen horen in CAPS_DENYLIST, niet hier nog een keer."""
    assert not (INITIALS_DENYLIST & CAPS_DENYLIST)


def test_schakelaar_staat_standaard_aan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_INITIALS_RESCAN_ENABLED", raising=False)
    assert initials_rescan_enabled() is True


def test_schakelaar_is_uit_te_zetten(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_INITIALS_RESCAN_ENABLED", "false")
    assert initials_rescan_enabled() is False


# --- integratie: het echte servicepad -------------------------------------

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def redacted_types(analyzer, text: str) -> dict[str, str]:
    results = analyze_text(analyzer, text, None)
    return {text[c.start : c.end]: c.entity_type for c in select_spans(text, results, [])}


def surname_is_covered(analyzer, text: str, surname: str) -> bool:
    return any(
        surname in span and entity == "PERSON"
        for span, entity in redacted_types(analyzer, text).items()
    )


@pytest.mark.parametrize(
    "surname", ["Zwiersen", "Veenhuizen", "Slotemaker", "Williamson", "Kowalski"]
)
def test_initialen_in_briefhoofd_worden_nu_geredigeerd(analyzer, surname: str) -> None:
    """De vijf gevallen die vóór deze herscan faalden."""
    text = f"Betreft: W.V. {surname}, geb. 14-03-1968\nPagina 1 / 2"

    assert surname_is_covered(analyzer, text, surname), f"{surname} bleef staan"


def test_gemeten_productiecasus(analyzer) -> None:
    """Regressie op het lek uit een productiebatch."""
    text = (
        "neurologische problematiek\n"
        "Betreft: W.V. Williamson, geb. 14-03-1968\n"
        "Pagina 2 / 2\n"
        "waaronder laboratoriumwaarden"
    )

    assert surname_is_covered(analyzer, text, "Williamson")


def test_medische_afkorting_wordt_niet_geredigeerd(analyzer) -> None:
    """Over-redactie kost LLM-begrip; de rem moet in het echte pad werken."""
    text = "I.V. Toediening gestart, patiënt reageerde goed op de medicatie."

    assert "Toediening" not in "".join(redacted_types(analyzer, text))


def test_genummerde_kop_wordt_niet_geredigeerd(analyzer) -> None:
    text = "A. Voorgeschiedenis\nPatiënt is bekend met astma sinds de jeugd."

    assert "Voorgeschiedenis" not in "".join(redacted_types(analyzer, text))
