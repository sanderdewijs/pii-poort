"""Bewaakt het uitrolregister en de epoch-afleiding die erop gebouwd is.

Aanleiding: `CLIENT`. Het entiteitstype zit in de HMAC, dus na die uitrol krijgt
dezelfde cliënt een ander token en lopen per-type reeksen over de productiestroom
niet door. Het register legt dat omslagpunt vast; deze test legt vast wat het
register moet kunnen, want een register dat niemand afdwingt vervalt tot een
bestand met losse aantekeningen — en dan draagt een reeks een epoch-label dat
nergens op slaat.

Het echte register hoort bij een installatie en zit niet in deze repo; het
voorbeeldregister legt het formaat vast.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shadowlab.deploys import (
    DEFAULT_DEPLOYS_PATH,
    EPOCH_AFTER,
    EPOCH_BEFORE,
    EPOCH_MIXED,
    EPOCH_UNKNOWN,
    EXAMPLE_DEPLOYS_PATH,
    behaviour_deploys,
    latest_behaviour_deploy,
    latest_omslag,
    load_deploys,
    omslag_points,
    parse_ts,
    shadowlab_deploys_path,
    token_epoch,
)

OMSLAG = {
    "ts": "2026-09-21T12:00:00Z",
    "rev": "abc1234",
    "note": "cliënt als CLIENT",
    "vps": True,
    "omslag": True,
    "omslag_note": "type zit in de HMAC",
    "token_types": {"PERSON": "CLIENT"},
}


def _summary(first: str | None, last: str | None, **extra) -> dict:
    window = {}
    if first:
        window["first"] = first
    if last:
        window["last"] = last
    return {"batch_id": "shadow-batch-x", "record_window": window, **extra}


# ------------------------------------------------------- het voorbeeldregister


def test_voorbeeldregister_is_leesbaar_en_volledig() -> None:
    """Elke regel draagt de velden waarop de rest van de keten rekent."""
    rows = load_deploys(EXAMPLE_DEPLOYS_PATH)
    assert rows, "het voorbeeldregister is leeg"
    for row in rows:
        assert parse_ts(row.get("ts")) is not None, f"onleesbare ts: {row!r}"
        assert row.get("rev"), f"regel zonder revisie: {row!r}"
        assert row.get("note"), f"regel zonder toelichting: {row!r}"
        assert isinstance(row.get("vps"), bool), f"vps ontbreekt of is geen bool: {row!r}"


def test_elke_bijzondere_regel_legt_zichzelf_uit() -> None:
    """``meting`` en ``omslag`` zijn waardeloos zonder de reden erbij.

    Een vlag zonder toelichting is precies de stille variant: het dashboard
    tekent een streep, en niemand kan nog nagaan waarvoor die staat.
    """
    for row in load_deploys(EXAMPLE_DEPLOYS_PATH):
        if row.get("meting"):
            assert row.get("meting_note"), f"meting zonder meting_note: {row['ts']}"
        if row.get("omslag"):
            assert row.get("omslag_note"), f"omslag zonder omslag_note: {row['ts']}"
            mapping = row.get("token_types")
            assert isinstance(mapping, dict) and mapping, (
                f"omslag zonder token_types-map: {row['ts']}"
            )
            assert all(
                isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()
            ), f"token_types is geen map van namen: {row['ts']}"


def test_register_staat_op_tijdsvolgorde() -> None:
    stamps = [parse_ts(row["ts"]) for row in load_deploys(EXAMPLE_DEPLOYS_PATH)]
    assert stamps == sorted(stamps), "regels staan niet oplopend in tijd"


def test_pad_komt_uit_de_omgeving(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SHADOWLAB_DEPLOYS_PATH", raising=False)
    assert shadowlab_deploys_path() == DEFAULT_DEPLOYS_PATH
    monkeypatch.setenv("SHADOWLAB_DEPLOYS_PATH", str(tmp_path / "eigen.jsonl"))
    assert shadowlab_deploys_path() == tmp_path / "eigen.jsonl"


def test_ontbrekend_register_is_leeg_en_geen_fout(tmp_path: Path) -> None:
    assert load_deploys(tmp_path / "bestaat-niet.jsonl") == []


def test_kapotte_regel_stopt_de_nachtrun_niet(tmp_path: Path) -> None:
    """Handwerk gaat mis; een halve regel mag de rapportage niet blokkeren."""
    path = tmp_path / "deploys.jsonl"
    path.write_text(
        json.dumps(OMSLAG) + "\n{ dit is geen json\n\n", encoding="utf-8"
    )
    assert len(load_deploys(path)) == 1


# --------------------------------------------------------- omslagpunten


def test_niet_uitgerolde_omslag_is_geen_grens() -> None:
    """``vps: false`` betekent: er is nog geen record aan de andere kant.

    De stempel op zo'n regel is de bouwtijd, niet het moment van omslag. Wie
    hem toch als grens neemt, deelt de reeks op een tijdstip waarop er niets
    veranderde.
    """
    pending = {**OMSLAG, "vps": False}
    assert omslag_points([pending]) == []
    assert latest_omslag([pending]) is None


def test_jongste_omslagpunt_wint() -> None:
    ouder = {**OMSLAG, "ts": "2026-01-01T00:00:00Z"}
    rows = [OMSLAG, ouder]
    assert latest_omslag(rows) == OMSLAG


def test_gewone_uitrol_is_geen_omslagpunt() -> None:
    assert omslag_points([{"ts": OMSLAG["ts"], "vps": True, "rev": "x"}]) == []


# ------------------------------------------------------------ token_epoch


def test_geen_omslagpunt_levert_geen_label() -> None:
    """None, niet ``onbekend``: er valt niets te markeren, dus ook niets te zeggen.

    Anders draagt elke toekomstige trendregel een sleutel die alleen maar meldt
    dat er geen grens bestaat.
    """
    assert token_epoch(_summary("2026-09-01T00:00:00Z", "2026-09-02T00:00:00Z"), []) is None


@pytest.mark.parametrize(
    ("first", "last", "verwacht"),
    [
        ("2026-09-19T00:00:00Z", "2026-09-20T00:00:00Z", EPOCH_BEFORE),
        ("2026-09-22T00:00:00Z", "2026-09-23T00:00:00Z", EPOCH_AFTER),
        ("2026-09-20T00:00:00Z", "2026-09-22T00:00:00Z", EPOCH_MIXED),
    ],
)
def test_venster_tegen_de_grens(first: str, last: str, verwacht: str) -> None:
    assert token_epoch(_summary(first, last), [OMSLAG]) == verwacht


def test_venster_over_de_grens_is_de_normale_toestand_na_een_uitrol() -> None:
    """De steekproef trekt een vol bewaarvenster lang uit beide werelden.

    ``gemengd`` is daarom geen randgeval maar de verwachte uitkomst in de twee
    weken na een uitrol — en precies de reden dat een batchvlag alléén niet
    volstaat.
    """
    batch = _summary("2026-09-14T09:00:00Z", "2026-09-25T09:00:00Z")
    assert token_epoch(batch, [OMSLAG]) == EPOCH_MIXED


def test_zonder_venster_telt_alleen_de_harde_richting() -> None:
    """Een record kan niet later verwerkt zijn dan de analyse ervan.

    Lag de analyse vóór de grens, dan lagen alle records dat ook — dat is hard.
    Andersom bewijst het niets, en dan is ``onbekend`` het eerlijke antwoord.
    """
    vroeg = _summary(None, None, timestamp="2026-08-01T00:00:00Z")
    laat = _summary(None, None, timestamp="2026-10-01T00:00:00Z")
    assert token_epoch(vroeg, [OMSLAG]) == EPOCH_BEFORE
    assert token_epoch(laat, [OMSLAG]) == EPOCH_UNKNOWN


def test_half_venster_wordt_niet_geraden() -> None:
    assert token_epoch(_summary("2026-09-22T00:00:00Z", None), [OMSLAG]) == EPOCH_UNKNOWN


def test_naieve_stempel_telt_als_utc() -> None:
    """Recordtijden staan in UTC; als lokale tijd lezen schuift de grens twee uur."""
    naief = parse_ts("2026-09-21 11:00:00")
    grens = parse_ts(OMSLAG["ts"])
    assert naief is not None and grens is not None
    assert naief < grens


def test_toelichting_alleen_waar_ze_iets_verklaart() -> None:
    """Op een batch vóór de grens is de omslagtoelichting een alinea over later.

    De regel stond met volledige toelichting onder elk productierapport uit de
    hele reeks — vijf regels tekst over een toekomst die dat rapport niet meet.
    """
    from shadowlab.deploys import omslag_note_line

    kort = omslag_note_line(OMSLAG, with_note=False)
    lang = omslag_note_line(OMSLAG)
    assert "`PERSON` → `CLIENT`" in kort
    assert OMSLAG["omslag_note"] not in kort
    assert OMSLAG["omslag_note"] in lang


# ------------------------------------------- welke uitrol de grens is voor pre/post

FIX = {"ts": "2026-08-17T12:00:00Z", "rev": "e9814c0", "note": "initialen-herscan",
       "vps": True, "meting": True, "meting_note": "presidio via analyze_text"}
METING_ONLY = {"ts": "2026-08-20T18:15:00Z", "rev": "45539c6", "note": "template-set v3",
               "vps": True, "meting": True, "meting_note": "v3 + volume", "gedrag": False}


def test_alleen_gedragsuitrollen_zijn_de_pre_post_grens() -> None:
    """De grens is de laatste uitrol die het redactiegedrag raakte.

    Alle drie deze regels staan op ``vps: true``, en de twee jongste zijn de
    verkeerde grens: de canary-uitrol van 20-08 veranderde alleen het
    meetinstrument, het omslagpunt alleen de vorm van de uitvoer. Zou een van
    beide de grens worden, dan leest elke productieresidual een vol
    bewaarvenster lang als "pre" en verdwijnt een echte regressie na 17-08 uit
    beeld.
    """
    rows = [FIX, METING_ONLY, OMSLAG]
    assert [r["rev"] for r in behaviour_deploys(rows)] == ["e9814c0"]
    assert latest_behaviour_deploy(rows) == FIX


def test_gedrag_afwezig_betekent_wel() -> None:
    """Een gewone uitrol hoeft niets te verklaren; een uitzondering wel.

    Afleiden uit ``meting`` kan niet: 17-08 was zowel een echte fix als een
    meetpuntwijziging. Vandaar een eigen, expliciet veld.
    """
    gewoon = {"ts": "2026-08-08T14:23:00Z", "rev": "90c9bf7", "note": "PR #2", "vps": True}
    assert behaviour_deploys([gewoon]) == [gewoon]
    assert behaviour_deploys([{**gewoon, "gedrag": False}]) == []


def test_niet_uitgerolde_regel_is_nooit_de_grens() -> None:
    assert behaviour_deploys([{**FIX, "vps": False}]) == []


def test_gedrag_is_een_bool_waar_het_staat() -> None:
    for row in load_deploys(EXAMPLE_DEPLOYS_PATH):
        if "gedrag" in row:
            assert isinstance(row["gedrag"], bool), f"gedrag is geen bool: {row['ts']}"


def test_het_voorbeeldregister_toont_elke_soort_regel() -> None:
    """Het voorbeeld is de documentatie van het formaat; een soort die ontbreekt
    is een soort die niemand invult.

    Een gedragsloze regel is een meting die ``app/`` niet raakt, en zegt dat
    zelf. De jongste gedragsuitrol is daardoor niet de jongste regel.
    """
    rows = load_deploys(EXAMPLE_DEPLOYS_PATH)
    zonder = [r for r in rows if not r.get("gedrag", True)]
    assert zonder and all(r.get("meting") and r.get("meting_note") for r in zonder)
    assert omslag_points(rows), "geen omslagpunt in het voorbeeld"
    assert any(not r["vps"] for r in rows), "geen aangekondigde uitrol in het voorbeeld"
    laatste = latest_behaviour_deploy(rows)
    assert laatste is not None and laatste["rev"] == "bbb2222"
