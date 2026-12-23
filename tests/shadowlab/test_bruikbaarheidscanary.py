"""Sjabloonset v5: canary's die iets anders vragen dan "weg".

Tot v4 mat shadowlab één ding: wat komt er te veel doorheen. Voor de RAG-keten
is wat er te veel wéggaat dezelfde soort regressie, en de datumoperator voegt
een derde uitkomst toe naast geredigeerd en gemist — gereduceerd
(``docs/datum-operator-ontwerp.md`` §5).

Wat hier bewaakt wordt is vooral de scheiding. Een canary die doet wat hij
moet doen mag de recallreeks niet omlaag trekken; zou dat wel gebeuren, dan
leest een geslaagde bruikbaarheidsmeting als een verslechterde redactor, en
die fout zou niemand zien omdat het cijfer gewoon een cijfer blijft.
"""

from __future__ import annotations

import random

import pytest

from shadowlab.analyze.pipeline import (
    EXPECT_GONE,
    EXPECT_REDUCED,
    EXPECT_SURVIVES,
    classify_expectation,
)
from shadowlab.canary.templates import (
    EXPECTATIONS,
    RELATIEWOORDEN,
    TEMPLATE_SET_VERSION,
    TEMPLATES,
    TEMPLATES_BY_ID,
    mangle_voornaam,
    render,
)

NIEUW = ("rommel_relatiewoord_voornaam", "plain_tijdlijn_bruikbaarheid", "plain_datum_reductie")


def test_de_set_is_opgehoogd() -> None:
    """Zonder ophoging is een recallbreuk niet van een regressie te scheiden."""
    assert TEMPLATE_SET_VERSION >= 5
    for template_id in NIEUW:
        assert template_id in TEMPLATES_BY_ID


def test_verwachtingen_blijven_binnen_de_gesloten_lijst() -> None:
    for template in TEMPLATES:
        for naam, spec in template.fields.items():
            assert spec.expect in EXPECTATIONS, f"{template.id}/{naam}: {spec.expect!r}"


def test_alleen_de_bruikbaarheidssjablonen_wijken_af_van_weg() -> None:
    """Elders zou een andere verwachting stil een injectie uit de recall halen.

    Sinds set v6 draagt ook ``embedded_labelregel_verificatie`` een veld met
    ``blijft``: de medische regel onder de naam
    (``docs/regelgrens-overredactie-ontwerp.md`` §5).
    """
    afwijkend = {
        t.id for t in TEMPLATES
        for spec in t.fields.values() if spec.expect != EXPECT_GONE
    }
    assert afwijkend == {
        "plain_tijdlijn_bruikbaarheid",
        "plain_datum_reductie",
        "embedded_labelregel_verificatie",
    }


# ------------------------------------------------------------ de ground truth


def test_de_tijdlijn_is_drie_losse_oplopende_jaartallen(tmp_path=None) -> None:
    """Volgorde en afstand zijn precies wat de canary moet bewaken.

    Drie losse jaartallen, elk over een eigen zin verspreid: dát is de vorm
    waar een extern model iets aan heeft, en het is ook de vorm waarin een
    redactor er één kan wegnemen zonder de andere twee te raken. Eén
    samengestelde waarde ("2006, 2009 en 2014") zou dat verschil verbergen.

    Uit niet-overlappende vensters, zodat de jaren altijd verschillend en
    altijd oplopend zijn; twee keer hetzelfde jaar maakt "ongewijzigd"
    dubbelzinnig.
    """
    for seed in range(25):
        rendered = render(TEMPLATES_BY_ID["plain_tijdlijn_bruikbaarheid"], random.Random(seed))
        jaren = [i for i in rendered.injections if i.type.startswith("DATE_YEAR")]

        assert len(jaren) == 3, "drie losse jaartallen, geen samengestelde waarde"
        waarden = [int(i.surface) for i in jaren]
        assert waarden == sorted(waarden) and len(set(waarden)) == 3, waarden
        for jaar in jaren:
            assert jaar.expect == EXPECT_SURVIVES
            assert jaar.expect_rest is None
            # Elk jaartal staat los in de tekst, niet in één opsomming.
            assert f"{jaar.surface}," not in rendered.text


def test_elk_jaartal_is_een_eigen_meting() -> None:
    """Zodat zichtbaar is wélk jaar sneuvelt, niet alleen dát er iets sneuvelde."""
    rendered = render(TEMPLATES_BY_ID["plain_tijdlijn_bruikbaarheid"], random.Random(8))
    posities = [i.start for i in rendered.injections if i.type.startswith("DATE_YEAR")]

    assert len(set(posities)) == 3
    assert posities == sorted(posities)


def test_de_reductiecanary_draagt_het_jaar_als_verwachte_rest() -> None:
    """Afgeleid bij het renderen, zodat maar één plek de datumnotatie kent."""
    for seed in range(25):
        rendered = render(TEMPLATES_BY_ID["plain_datum_reductie"], random.Random(seed))
        datum = next(i for i in rendered.injections if i.type == "DATE_FULL")
        assert datum.expect == EXPECT_REDUCED
        assert datum.expect_rest and datum.expect_rest in datum.surface
        dag = int(datum.surface[:2])
        assert dag > 12, "een dag onder de 13 is als maand te lezen; dan meet je de notatie"


def test_de_relatiewoordcanary_injecteert_een_losse_voornaam() -> None:
    """De helft van de lekken uit een reviewronde had deze vorm, en geen sjabloon had hem.

    Hij telt gewoon in de recall mee en hoort in het begin te missen: dat is
    het nulpunt waartegen de relatiewoord-regel straks gelezen wordt.
    """
    rendered = render(TEMPLATES_BY_ID["rommel_relatiewoord_voornaam"], random.Random(3))
    naam = rendered.injections[0]

    assert naam.expect == EXPECT_GONE
    assert " " not in naam.surface, "een losse voornaam, geen volledige naam"
    assert naam.surface in naam.canonical and naam.surface != naam.canonical
    assert any(f"{woord} {naam.surface}" in rendered.text for woord in RELATIEWOORDEN)
    assert naam.role == "DERDE"


@pytest.mark.parametrize("seed", range(10))
def test_de_voornaam_blijft_lang_genoeg_voor_fragmentdetectie(seed: int) -> None:
    """Onder de vier tekens ziet ``significant_fragments`` een deellek niet."""
    rendered = render(TEMPLATES_BY_ID["rommel_relatiewoord_voornaam"], random.Random(seed))

    assert len(rendered.injections[0].surface) >= 4


def test_mangle_voornaam_houdt_alleen_het_eerste_woord() -> None:
    assert mangle_voornaam("Anna de Wildeboer", random.Random(1)) == "Anna"
    assert mangle_voornaam("Piet", random.Random(1)) == "Piet"


# ------------------------------------------------------------- de classificatie


@pytest.mark.parametrize(
    ("expect", "surface", "rest", "redacted", "verwacht"),
    [
        # blijft: de tijdlijn moet er teken voor teken nog staan.
        (EXPECT_SURVIVES, "2002, 2007 en 2017", None, "sinds 2002, 2007 en 2017.", "ok"),
        (EXPECT_SURVIVES, "2002, 2007 en 2017", None, "sinds <DATE_TIME_a1>.", "kapot"),
        (EXPECT_SURVIVES, "2002, 2007 en 2017", None, "sinds 2002 en 2017.", "kapot"),
        # gereduceerd: datum weg, jaar blijft.
        (EXPECT_REDUCED, "21-12-1982", "1982", "consult op 1982 besproken", "ok"),
        (EXPECT_REDUCED, "21-12-1982", "1982", "consult op 21-12-1982 besproken", "niet_gereduceerd"),
        (EXPECT_REDUCED, "21-12-1982", "1982", "consult op <DATE_TIME_b2> besproken", "te_veel_weg"),
    ],
)
def test_classificatie_van_een_afwijkende_verwachting(
    expect: str, surface: str, rest: str | None, redacted: str, verwacht: str
) -> None:
    """``niet_gereduceerd`` is het nulpunt vóór de uitrol, ``te_veel_weg`` de echte fout.

    Het onderscheid moet in het cijfer zitten en niet in het hoofd van wie het
    leest: zolang de datumoperator niet draait staat de hele datum er nog, en
    dat hoort als "nog niet uitgerold" te lezen. Verdwijnt ook het jaartal,
    dan is de tijdlijn kapot en dat is wél een regressie.
    """
    injection = {"surface": surface, "expect": expect, "expect_rest": rest}

    assert classify_expectation(injection, redacted) == verwacht


def test_een_manifest_van_voor_v5_telt_als_weg() -> None:
    """Oude manifesten dragen het veld niet; dan geldt het oude gedrag."""
    assert classify_expectation({"surface": "Anna", "expect": None}, "Anna") == "ok"
    assert classify_expectation({"surface": "Anna"}, "Anna") == "ok"


# ---------------------------------------------- de scheiding in de analyse

def _manifest(request_id: str, injections: list[dict]) -> dict:
    return {
        "manifest_version": 1,
        "request_id": request_id,
        "vault_id": "shadowlab-test",
        "source": "shadowlab-canary",
        "timestamp": "2026-09-22T21:00:00+00:00",
        "template_id": "plain_tijdlijn_bruikbaarheid",
        "template_set": 5,
        "difficulty": "plain",
        "injections": injections,
    }


def _run(tmp_path, redacted: str, injections: list[dict]) -> dict:
    import json

    from shadowlab.analyze.pipeline import analyze_batch, load_manifest_index, resolve_layers

    batch = tmp_path / "shadow-batch-v5.jsonl"
    batch.write_text(json.dumps({
        "request_id": "req_v5", "vault_id": "shadowlab-test", "spans": [],
        "source": "shadowlab-canary", "timestamp": "2026-09-22 21:00:00",
        "redacted_text": redacted,
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest = tmp_path / "canary-manifest-20260922.jsonl"
    manifest.write_text(
        json.dumps(_manifest("req_v5", injections), ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return analyze_batch(
        batch, tmp_path / "findings", load_manifest_index([manifest]),
        resolve_layers(["presidio"]),
    )


def test_een_geslaagde_bruikbaarheidscanary_raakt_de_recall_niet(tmp_path) -> None:
    """De kern van deze uitbreiding, en de makkelijkste om stil te breken.

    Een tijdlijn die er ongewijzigd doorheen komt doet precies wat hij moet
    doen. Telde hij als injectie mee, dan zou hij als volledige misser worden
    geboekt en zakt ``strict_recall`` terwijl er niets mis is. Het cijfer
    blijft dan een cijfer en niemand ziet het.
    """
    summary = _run(
        tmp_path,
        "Klachten sinds 2002, 2007 en 2017. Besproken met <PERSON_a1b2>.",
        [
            {"type": "DATE_TIMELINE", "canonical": "2002, 2007 en 2017",
             "surface": "2002, 2007 en 2017", "start": 14,
             "expect": "blijft", "expect_rest": None},
            {"type": "PERSON", "canonical": "Anna de Wildeboer",
             "surface": "Anna de Wildeboer", "start": 50,
             "expect": "weg", "expect_rest": None},
        ],
    )

    assert summary["injections_seen"] == 1, "alleen de PERSON telt in de recall mee"
    assert summary["strict_recall"] == pytest.approx(1.0)
    assert summary["redactor_misses"]["total"] == 0
    assert summary["usability"]["seen"] == 1
    assert summary["usability"]["by_expect"] == {"blijft:ok": 1}


def test_een_kapotte_tijdlijn_is_luid_maar_telt_niet_als_missende_recall(tmp_path) -> None:
    """De andere foutrichting hoort zichtbaar te zijn, en apart."""
    summary = _run(
        tmp_path,
        "Klachten sinds <DATE_TIME_c3d4>. Besproken met <PERSON_a1b2>.",
        [
            {"type": "DATE_TIMELINE", "canonical": "2002, 2007 en 2017",
             "surface": "2002, 2007 en 2017", "start": 14,
             "expect": "blijft", "expect_rest": None},
        ],
    )

    assert summary["usability"]["by_expect"] == {"blijft:kapot": 1}
    assert summary["injections_seen"] == 0
    assert summary["strict_recall"] is None, "geen recall-canary's, dus geen recallcijfer"


def test_de_reductiecanary_leest_voor_de_uitrol_als_nulpunt(tmp_path) -> None:
    """Zolang de datumoperator niet draait staat de datum er nog. Dat is de
    verwachte toestand van vandaag, geen regressie — en het cijfer moet dat
    zelf zeggen in plaats van het aan de lezer over te laten."""
    summary = _run(
        tmp_path,
        "Eerste consult op 21-12-1982 besproken met <PERSON_a1b2>.",
        [
            {"type": "DATE_FULL", "canonical": "21-12-1982", "surface": "21-12-1982",
             "start": 18, "expect": "gereduceerd", "expect_rest": "1982"},
        ],
    )

    assert summary["usability"]["by_expect"] == {"gereduceerd:niet_gereduceerd": 1}
    assert summary["injections_seen"] == 0
    assert summary["redactor_misses"]["total"] == 0, (
        "een niet-gereduceerde datum is geen redactor-misser; hij zou de "
        "missercurve laten pieken op het moment dat er niets veranderd is"
    )


# ----------------------------------------------------- rapport en trendreeks

def test_het_rapport_noemt_het_verschil_tussen_nulpunt_en_regressie() -> None:
    """Twee getallen die er hetzelfde uitzien moeten verschillende woorden krijgen.

    "Datum staat er nog" is de verwachte toestand tot de datumoperator wordt
    uitgerold; "datum en jaartal allebei weg" sloopt de tijdlijn. Staan ze
    zonder uitleg naast elkaar, dan leest de verkeerde als goed nieuws.
    """
    from shadowlab.report import _usability_lines

    tekst = "\n".join(_usability_lines({
        "seen": 3,
        "by_expect": {"blijft:kapot": 1, "gereduceerd:niet_gereduceerd": 2},
    }))

    assert "operator niet uitgerold" in tekst
    assert "1 keer ging er te veel weg" in tekst
    assert "tellen" in tekst and "niet mee in de recallcijfers" in tekst


def test_zonder_bruikbaarheidscanary_zwijgt_het_rapport() -> None:
    """Een lege tabel zou suggereren dat er gemeten is."""
    from shadowlab.report import _usability_lines

    assert _usability_lines({}) == []
    assert _usability_lines({"seen": 0, "by_expect": {}}) == []


def test_de_trendregel_krijgt_pas_een_sleutel_als_er_gemeten_is() -> None:
    """Een nul in een rij van vóór v5 zou als "gemeten en goed" gelezen worden."""
    from shadowlab.report import trend_row

    oud = trend_row({"batch_id": "shadow-batch-oud", "entries": 1})
    nieuw = trend_row({
        "batch_id": "shadow-batch-v5", "entries": 1,
        "usability": {"seen": 2, "by_expect": {"blijft:ok": 2}},
    })

    assert "usability_seen" not in oud
    assert nieuw["usability_seen"] == 2
    assert nieuw["usability_by_expect"] == {"blijft:ok": 2}


# --------------------------------------------- nagelopen op de Cowork-lijst

def test_het_relatiewoord_varieert_en_is_geen_injectie() -> None:
    """Eén vaste formulering zou maar één derde van het patroon meten.

    De regel van stap 4 zou dan kunnen slagen op "mijn man" en falen op "onze
    huisarts" zonder dat de meting het ziet. Het woord zelf is géén
    persoonsgegeven: als injectie opgevoerd zou het de recall omlaag trekken
    voor iets wat juist moet blijven staan.
    """
    gezien = set()
    for seed in range(60):
        rendered = render(TEMPLATES_BY_ID["rommel_relatiewoord_voornaam"], random.Random(seed))
        woord = next(w for w in RELATIEWOORDEN if w in rendered.text)
        gezien.add(woord)
        assert [i.type for i in rendered.injections] == ["PERSON"], (
            "het relatiewoord hoort geen injectie te zijn"
        )
    assert len(gezien) >= 4, f"te weinig variatie: {sorted(gezien)}"
    assert "onze huisarts" in RELATIEWOORDEN, "de rolvariant hoort erbij"


def test_de_consultdatum_kan_niet_als_geboortedatum_gelezen_worden() -> None:
    """De geboortedatum is in dit stelsel geen datum-in-vrije-tekst.

    Die komt via ``known_entities`` binnen en wordt een token; de
    canary-runner stuurt die niet mee. Een jaartal uit de jaren zestig achter
    "eerste consult op" zou de twee regimes in de ground truth door elkaar
    halen (``docs/datum-operator-ontwerp.md`` §1).
    """
    for seed in range(40):
        rendered = render(TEMPLATES_BY_ID["plain_datum_reductie"], random.Random(seed))
        datum = next(i for i in rendered.injections if i.type == "DATE_FULL")

        assert int(datum.expect_rest) >= 2016, datum.surface


def test_geen_enkel_sjabloon_leunt_op_known_entities() -> None:
    """De runner stuurt ze niet, dus ground truth die ze veronderstelt is fout."""
    import inspect

    from shadowlab.canary import runner

    assert "known_entities" not in inspect.getsource(runner)


def test_literals_blijven_buiten_de_ground_truth() -> None:
    """Een literal is context. Kwam hij in de injecties, dan telde hij in recall."""
    for template in TEMPLATES:
        rendered = render(template, random.Random(1))
        assert len(rendered.injections) == len(template.fields)
