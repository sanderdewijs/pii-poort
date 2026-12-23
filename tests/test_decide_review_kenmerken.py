"""Bewaking op ``scripts/decide_review_kenmerken.py``: er komt geen tekst uit.

De snippets in de reviewwachtrij zijn echte dossierteksten. Het kenmerkenscript
bestaat om die te kunnen analyseren zonder dat iemand ze leest, en de enige
manier om die belofte hard te maken is een canary: nep-items waarvan snippet,
kandidaat én notitie een herkenbare reeks bevatten, en de eis dat die reeks
nergens in stdout, stderr of het csv terugkomt. Die
test is de reden dat het script bestaat.

De vorm-signatuur wordt hier apart getoetst, want dat is de plek waar inhoud
het makkelijkst door zou lekken: een signatuur die lengte of letters bewaart
is een gedeeltelijke kopie van de tekst.
"""

from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import decide_review_kenmerken as kenmerken  # noqa: E402

CANARY = "Zebrapad-Qx7731"
"""Komt in geen enkel kenmerk terug: geen categorie, geen type, geen signatuur."""

VARIANTEN = (CANARY, CANARY.lower(), CANARY.upper(), "ebrapad", "7731")
"""Ook een deel van de canary, of een andere kast, mag er niet uit komen."""


def _snippet(voor: str, kandidaat: str, na: str) -> str:
    """Zelfde vorm als build_report.py: 30 tekens context aan weerszijden."""
    assert len(voor) <= kenmerken.SNIPPET_OFFSET
    return voor + kandidaat + na


def _schrijf_nep_shadowlab(base: Path) -> list[dict]:
    """Vijf kandidaten met de canary in snippet, kandidaat en notitie.

    Eén staat aan het begin van het document (start < 30), één is een
    pseudoniemtoken, één komt twee keer in zijn snippet voor, één bevat cijfers.
    Zo wordt elk kenmerk ten minste één keer op een niet-standaardwaarde gezet.
    De vijfde is een DATE_TIME-"lek": buiten de redactiescope, dus buiten de
    tabellen maar wél in het csv.
    """
    voor = f"tekst met {CANARY} erin ".ljust(30)[:30]
    na = f" en nog {CANARY} erna".ljust(30)[:30]
    items = [
        # begin van het document: start=5, dus offset 5 en geen 30
        dict(request_id="req-1", start=5, end=5 + len(f"Jan {CANARY}"),
             type="PERSON", score=0.85, kandidaat=f"Jan {CANARY}",
             snippet=_snippet("Aan: ", f"Jan {CANARY}", na),
             verdict="lek", category=None, predicted_fp_reason=None),
        # vals alarm met menselijke categorie; kandidaat in kleine letters
        dict(request_id="req-2", start=200, end=200 + len(f"beste {CANARY.lower()}"),
             type="PERSON", score=0.85, kandidaat=f"beste {CANARY.lower()}",
             snippet=_snippet(voor, f"beste {CANARY.lower()}", na),
             verdict="vals_alarm", category="briefwending",
             predicted_fp_reason="briefwending"),
        # cijfers, en de kandidaat komt twee keer voor in de snippet
        dict(request_id="req-3", start=400, end=400 + len(f"06{CANARY}12"),
             type="NL_PHONE", score=0.4, kandidaat=f"06{CANARY}12",
             snippet=_snippet(voor, f"06{CANARY}12", f" of 06{CANARY}12".ljust(30)[:30]),
             verdict="vals_alarm", category="geen geldig BSN-formaat",
             predicted_fp_reason=None),
        # al een pseudoniemtoken; canary staat eromheen
        dict(request_id="req-4", start=900, end=900 + len("PERSON_a4f2c1"),
             type="PERSON", score=0.85, kandidaat="PERSON_a4f2c1",
             snippet=_snippet(voor[:-1] + "<", "PERSON_a4f2c1", ">" + na[:-1]),
             verdict="lek", category=None, predicted_fp_reason=None),
        # datum: door de reviewer 'lek' genoemd, maar geen beleidsschending
        dict(request_id="req-5", start=1200, end=1200 + len(f"12-{CANARY}-2026"),
             type="DATE_TIME", score=0.6, kandidaat=f"12-{CANARY}-2026",
             snippet=_snippet(voor, f"12-{CANARY}-2026", na),
             verdict="lek", category=None, predicted_fp_reason=None),
    ]
    (base / "findings").mkdir(parents=True)
    (base / "review").mkdir(parents=True)
    with (base / "findings" / "2026-09-01.jsonl").open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps({
                "request_id": it["request_id"], "start": it["start"], "end": it["end"],
                "type": it["type"], "score": it["score"], "snippet": it["snippet"],
            }, ensure_ascii=False) + "\n")
    with (base / "review" / "verdicts.jsonl").open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps({
                "request_id": it["request_id"], "target": "residual",
                "span": [it["start"], it["end"]], "type": it["type"],
                "verdict": it["verdict"], "category": it["category"],
                "predicted_fp_reason": it["predicted_fp_reason"],
                "note": f"notitie over {CANARY}",
            }, ensure_ascii=False) + "\n")
    return items


def _schrijf_dump(pad: Path, items: list[dict]) -> None:
    """Een backtest-``--dump`` met de canary in kandidaat en snippet."""
    with pad.open("w", encoding="utf-8") as fh:
        for rang, it in enumerate(items, start=1):
            fh.write(json.dumps({
                "rang": rang, "score": 1.0 / rang, "fail_open": rang == 4,
                "waar": it["verdict"] == "lek", "kandidaat": it["kandidaat"],
                "type": it["type"], "fp_reden": it["predicted_fp_reason"],
                "snippet": it["snippet"], "request_id": it["request_id"],
                "start": it["start"], "end": it["end"],
            }, ensure_ascii=False) + "\n")


@pytest.fixture
def nep_shadowlab(tmp_path: Path) -> tuple[Path, list[dict]]:
    base = tmp_path / "shadowlab"
    return base, _schrijf_nep_shadowlab(base)


def _assert_geen_canary(tekst: str, waar: str) -> None:
    for variant in VARIANTEN:
        assert variant not in tekst, f"{variant!r} lekt via {waar}"


def test_er_komt_geen_tekst_uit(nep_shadowlab, capsys) -> None:
    """De reden dat het script bestaat."""
    base, items = nep_shadowlab
    rc = kenmerken.main(["--shadowlab", str(base)])
    uit = capsys.readouterr()
    assert rc == 0, uit.out + uit.err

    _assert_geen_canary(uit.out, "stdout")
    _assert_geen_canary(uit.err, "stderr")

    csv_pad = base / "review" / "kenmerken.csv"
    inhoud = csv_pad.read_text(encoding="utf-8")
    _assert_geen_canary(inhoud, str(csv_pad))

    rijen = list(csv.DictReader(inhoud.splitlines()))
    assert len(rijen) == len(items)
    kolommen = set(rijen[0])
    from shadowlab.review import _PII_FIELDS
    assert not kolommen & _PII_FIELDS, kolommen & _PII_FIELDS
    assert not kolommen & {"kandidaat", "note", "notitie"}, kolommen
    assert kolommen == set(kenmerken.CSV_KOLOMMEN)


def test_scores_uit_een_dump_lekken_ook_niet(nep_shadowlab, tmp_path: Path, capsys) -> None:
    """De dump bevat snippets; ``--scores`` mag alleen het getal overnemen."""
    base, items = nep_shadowlab
    dump = tmp_path / "dump.jsonl"
    _schrijf_dump(dump, items)
    rc = kenmerken.main(["--shadowlab", str(base), "--scores", str(dump)])
    uit = capsys.readouterr()
    assert rc == 0, uit.out + uit.err

    _assert_geen_canary(uit.out, "stdout")
    inhoud = (base / "review" / "kenmerken.csv").read_text(encoding="utf-8")
    _assert_geen_canary(inhoud, "kenmerken.csv")

    rijen = {r["request_id"]: r for r in csv.DictReader(inhoud.splitlines())}
    assert rijen["req-1"]["p_lek"] == "1.0"
    assert rijen["req-4"]["fail_open"] == "ja"
    assert "p_lek" in uit.out


def test_scores_uit_het_nachtbestand_koppelen_op_de_span(
    nep_shadowlab, tmp_path: Path, capsys
) -> None:
    """``--scores`` leest ook ``review/decide_scores.jsonl`` van de nachtstap.

    Dat bestand heeft geen snippet en geen kandidaat — koppelen kan alleen op
    ``(request_id, span)``. Een overgeslagen kandidaat telt hier als fail-open,
    net als in de backtest: geen oordeel betekent bovenaan, nooit onderaan.
    """
    base, items = nep_shadowlab
    scorebestand = tmp_path / "decide_scores.jsonl"
    with scorebestand.open("w", encoding="utf-8") as fh:
        for rang, it in enumerate(items, start=1):
            overgeslagen = rang == 4
            fh.write(json.dumps({
                "ts": "2026-09-22T21:45:00+00:00",
                "batch_id": it.get("batch_id", "shadow-batch-x"),
                "request_id": it["request_id"],
                "span": [it["start"], it["end"]],
                "schema": "pii.restlek.v1",
                "model": "qwen3-4b-instruct-2507",
                "quant": "Q4_K_M",
                "labelset_hash": "aaaaaaaaaaaa",
                "prompt_hash": "bbbbbbbbbbbb",
                "probs": None if overgeslagen else {"LEK": 1.0 / rang,
                                                    "VALS_ALARM": 1 - 1.0 / rang},
                "label_mass": None if overgeslagen else 0.97,
                "skipped": "timeout" if overgeslagen else None,
            }, ensure_ascii=False) + "\n")

    rc = kenmerken.main(["--shadowlab", str(base), "--scores", str(scorebestand)])
    uit = capsys.readouterr()
    assert rc == 0, uit.out + uit.err

    _assert_geen_canary(uit.out, "stdout")
    inhoud = (base / "review" / "kenmerken.csv").read_text(encoding="utf-8")
    rijen = {r["request_id"]: r for r in csv.DictReader(inhoud.splitlines())}
    assert rijen["req-1"]["p_lek"] == "1.0"
    assert rijen["req-4"]["fail_open"] == "ja"


def test_typen_buiten_de_redactiescope_blijven_uit_de_tabellen(nep_shadowlab, capsys) -> None:
    """Een DATE_TIME-'lek' is 'echt een datum', geen beleidsschending; hij mag de
    lift van cijfers en score niet vertekenen. In het csv staat hij wel, gemerkt."""
    base, _ = nep_shadowlab
    assert kenmerken.main(["--shadowlab", str(base)]) == 0
    uit = capsys.readouterr().out
    assert "Buiten de redactiescope: 1 kandidaten (DATE_TIME 1), waarvan 1 als lek" in uit
    assert "4 kandidaten in de tabellen, waarvan 2 bevestigd lek" in uit
    assert "DATE_TIME" not in uit.split("\ntype\n", 1)[1].split("\n\n", 1)[0]

    inhoud = (base / "review" / "kenmerken.csv").read_text(encoding="utf-8")
    rijen = {r["request_id"]: r for r in csv.DictReader(inhoud.splitlines())}
    assert rijen["req-5"]["scope"] == "buiten"
    assert rijen["req-1"]["scope"] == "redactie"

    assert kenmerken.main(["--shadowlab", str(base), "--scope", "alle"]) == 0
    uit = capsys.readouterr().out
    assert "5 kandidaten in de tabellen, waarvan 3 bevestigd lek" in uit
    _assert_geen_canary(uit, "stdout met --scope alle")


def test_categorietabel_gaat_alleen_over_valse_alarmen() -> None:
    """Alleen een vals alarm krijgt een categorie; een lek/vals-tabel zou een
    tautologie zijn. Wat telt is hoeveel fp_reason() al zag aankomen."""
    tabel = kenmerken.categorie_tabel([
        {"lek": "ja", "category": "", "predicted_fp_reason": ""},
        {"lek": "nee", "category": "briefwending", "predicted_fp_reason": "briefwending"},
        {"lek": "nee", "category": "briefwending", "predicted_fp_reason": ""},
        {"lek": "nee", "category": "beroep/rol", "predicted_fp_reason": "briefwending"},
        {"lek": "nee", "category": "beroep/rol", "predicted_fp_reason": ""},
    ])
    per = {r["waarde"]: r for r in tabel}
    assert set(per) == {"briefwending", "beroep/rol"}
    assert per["briefwending"]["n"] == 2 and per["briefwending"]["aandeel"] == 0.5
    assert per["briefwending"]["voorspeld_gelijk"] == 1
    assert per["briefwending"]["niet_voorspeld"] == 1
    assert per["beroep/rol"]["voorspeld_anders"] == 1
    assert per["beroep/rol"]["niet_voorspeld"] == 1


def test_kenmerken_zijn_wat_het_ontwerp_belooft(nep_shadowlab) -> None:
    """Elk kenmerk uit §5 staat erin, met de waarde die de fixture uitlokt."""
    base, _ = nep_shadowlab
    items, _telling = kenmerken.laad_items(base)
    rijen = {r["request_id"]: r for r in (kenmerken.kenmerken_van(it) for it in items)}

    assert rijen["req-1"]["positie"] == "begin"
    assert rijen["req-2"]["positie"] == "midden"
    assert rijen["req-1"]["lek"] == "ja"
    assert rijen["req-2"]["category"] == "briefwending"
    assert rijen["req-2"]["predicted_fp_reason"] == "briefwending"
    assert rijen["req-3"]["cijfers"] == "ja"
    assert rijen["req-1"]["cijfers"] == "ja"  # de canary bevat cijfers
    assert rijen["req-3"]["herhaald"] == "ja"
    assert rijen["req-1"]["herhaald"] == "nee"
    assert rijen["req-4"]["pseudoniemtoken"] == "ja"
    assert rijen["req-1"]["pseudoniemtoken"] == "nee"
    assert rijen["req-1"]["n_woorden"] == 2
    assert rijen["req-3"]["n_woorden"] == 1
    for rij in rijen.values():
        _assert_geen_canary(json.dumps(rij, ensure_ascii=False), "kenmerken_van()")


@pytest.mark.parametrize(
    ("tekst", "signatuur"),
    [
        ("Jan de Vries", "Xx x Xx"),
        ("J. de Vries", "X. x Xx"),
        ("0612345678", "9"),
        ("06-12345678", "9-9"),
        ("JANSEN", "X"),
        ("McDonald", "XxXx"),
        ("NL91ABNA0417164300", "X9X9"),
        ("BSN ######", "X #"),
        ("  meerdere   spaties  ", "x x"),
        ("Zoë Müller", "Xx Xx"),
        ("", ""),
    ],
)
def test_vorm_signatuur_bewaart_geen_lengte_of_inhoud(tekst: str, signatuur: str) -> None:
    assert kenmerken.vorm_signatuur(tekst) == signatuur


def test_vorm_signatuur_is_begrensd() -> None:
    """Een lange kandidaat mag geen lange signatuur worden; ook dat is informatie."""
    lang = "a1" * 500
    s = kenmerken.vorm_signatuur(lang)
    assert len(s) <= kenmerken.SIGNATUUR_MAX + 1
    assert s.endswith("…")


def test_lift_is_aandeel_lek_in_de_groep_tegen_het_geheel() -> None:
    tabel = kenmerken.tabel_voor("x", [
        {"x": "a", "lek": "ja"}, {"x": "a", "lek": "nee"},
        {"x": "b", "lek": "nee"}, {"x": "b", "lek": "nee"},
    ])
    per_waarde = {r["waarde"]: r for r in tabel}
    assert per_waarde["a"]["lek"] == 1 and per_waarde["a"]["vals_alarm"] == 1
    assert per_waarde["a"]["lift"] == pytest.approx(2.0)  # 50% tegen 25%
    assert per_waarde["b"]["lift"] == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("signatuur", "hoofdletter"),
    [
        ("Xx", True), ("X", True), ("x Xx", True), ("Xx/Xx Xx", True), ("Xx.", True),
        ("Xx x", False), ("x x", False), ("x", False), ("X-x", False), ("9-x x", False),
        ("9", False), ("Xx x X", True), ("", False), ("#", False),
    ],
)
def test_laatste_woord_hoofdletter(signatuur: str, hoofdletter: bool) -> None:
    assert kenmerken.laatste_woord_hoofdletter(signatuur) is hoofdletter


def test_leesvolgorde_orakel_en_toeval() -> None:
    """Het orakel vindt alles bij n_lek; toeval ergens tussen n_lek en n."""
    items = [kenmerken.Item(request_id=str(i), start=0, end=1, type="PERSON", snippet="",
                            kandidaat="", detector_score=0.0, fp_reden=None, lek=(i % 5 == 0))
             for i in range(40)]
    n_lek = sum(1 for it in items if it.lek)
    rng = random.Random(1)
    orakel = kenmerken.leesvolgorde(items, [0 if it.lek else 1 for it in items], rng, 50)
    assert orakel["lezen_voor_100pct"] == n_lek
    toeval = kenmerken.leesvolgorde(items, [0] * len(items), rng, 50)
    assert n_lek <= toeval["lezen_voor_100pct"] <= len(items)
    assert toeval["band_100pct"][0] <= toeval["lezen_voor_100pct"] <= toeval["band_100pct"][1]
    assert kenmerken.groepen(items, [0 if it.lek else 1 for it in items]) == [
        (0, n_lek, n_lek), (1, len(items) - n_lek, 0)]


def test_leesvolgorde_staat_in_de_uitvoer(nep_shadowlab, tmp_path: Path, capsys) -> None:
    base, items = nep_shadowlab
    dump = tmp_path / "dump.jsonl"
    _schrijf_dump(dump, items)
    assert kenmerken.main(["--shadowlab", str(base), "--scores", str(dump)]) == 0
    uit = capsys.readouterr().out
    assert "leesvolgorde:" in uit
    for naam in ("willekeurig", "regel 1 + 2", "decide() p(LEK)", "orakel"):
        assert naam in uit
    _assert_geen_canary(uit, "leesvolgorde")


def test_pseudoniemtoken_volgt_de_service() -> None:
    """De lokale herkenning mag niet afwijken van ``TOKEN_PATTERN`` in de service.

    Het script importeert ``app`` bewust niet (dat trekt Presidio en spaCy mee);
    daarom hier de controle dat de kopie hetzelfde herkent.
    """
    from app.pseudonymizer import TOKEN_PATTERN
    for voorbeeld in ("<PERSON_a4f2c1>", "<NL_BSN_0123456789abcdef>", "<CLIENT_ab12>"):
        assert TOKEN_PATTERN.search(voorbeeld)
        assert kenmerken.TOKEN_RE.search(voorbeeld)
    for niet in ("<PERSON_abc>", "<person_a4f2c1>", "PERSON a4f2c1", "<PERSON_A4F2C1>"):
        assert not TOKEN_PATTERN.search(niet)
        assert not kenmerken.TOKEN_RE.search(niet)
