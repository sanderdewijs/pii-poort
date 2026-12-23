"""Guardtests voor de koppeling van reid.jsonl naar vraag B.

Ontwerp: docs/herleidbaarheidsmeting-ontwerp.md §3.1 (koppeling naar vraag B)
en §4. Vraag A en B
blijven strikt gescheiden: een ontbrekende meting vult niets in uit het
quasi-oppervlak, en reid-rijen mogen vraag A niet raken.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from shadowlab.report import (
    REID_FILENAME,
    TREND_FILENAME,
    generate_periode_report,
    periode_rapport,
    periode_rapport_markdown,
)

SINDS = date(2026, 9, 1)
TOT = date(2026, 9, 30)


def _trend() -> list[dict]:
    return [{
        "batch_id": "in",
        "record_last": "2026-09-10 12:00:00",
        "production_records": 6,
        "injections": {"total": 80, "clean": 76, "partial": 2, "missed": 2},
    }]


def _verdicts() -> list[dict]:
    return [
        {"batch_id": "in", "verdict": "lek", "type": "NL_BSN",
         "herleidbaarheid": "direct"},
        {"batch_id": "in", "verdict": "vals_alarm", "type": "DATE_TIME",
         "herleidbaarheid": "quasi"},
    ]


def _reid(**overrides) -> dict:
    """Recordvorm uit herleidbaarheidsmeting-ontwerp §3.1."""
    row = {
        "schema": 1,
        "gemeten_op": "2026-09-15",
        "populatie": {"n": 500, "seed": 1},
        "regime": {"datumoperator": "year", "redact_date_time": False},
        "achtergrondkennis": "zorgcliënt; grove demografie",
        "drempel": 5,
        "dossiers": 500,
        "k_verdeling": {"k=1": 0.41, "k<=5": 0.77, "k<=10": 0.88},
        "meetlatten": [
            {"herkomst": {
                "meetlat": "grok", "cli": "grok", "cli_versie": "grok 1.0.41",
                "model_gevraagd": "grok-4.7",
                "model_gerapporteerd": ["grok-4.7-build"],
                "aanroepen": 500, "uitval": {}, "kosten_usd": 7.1,
            },
             "score": {"dossiers": 500, "pogingen": 212, "raak": 190,
                       "precisie": 0.9, "recall": 0.38},
             "volledig": True},
            {"herkomst": {
                "meetlat": "codex", "cli": "codex",
                "model_gevraagd": "gpt-5.6-sol",
                "model_gerapporteerd": None,
                "aanroepen": 500, "uitval": {},
            },
             "score": {"dossiers": 500, "pogingen": 180, "raak": 150,
                       "precisie": 0.83, "recall": 0.30},
             "volledig": True},
        ],
        "worst_case": {
            "modellen": ["codex", "grok"], "dossiers": 500,
            "herleid_door_minstens_een": 231, "onbeslist": 0,
            "worst_case_recall": 0.46, "ondergrens": False,
        },
        "volledig": True,
    }
    row.update(overrides)
    return row


def _onvolledig(**overrides) -> dict:
    """Onvolledige run: zelfde vorm, uitdrukkelijk geen volledige meting."""
    row = _reid(
        gemeten_op="2026-09-20",
        volledig=False,
        worst_case={
            "modellen": ["grok"], "dossiers": 500,
            "herleid_door_minstens_een": 50, "onbeslist": 12,
            "worst_case_recall": 0.10, "ondergrens": True,
        },
        k_verdeling={"k=1": 0.20, "k<=5": 0.40, "k<=10": 0.55},
    )
    row.update(overrides)
    return row


def _rapport(reid_rows=None):
    return periode_rapport(
        _trend(), _verdicts(), sinds=SINDS, tot=TOT, reid_rows=reid_rows,
    )


def _sectie(md: str, titel: str) -> str:
    marker = f"## {titel}"
    start = md.index(marker)
    nxt = md.find("\n## ", start + 1)
    return md[start:] if nxt < 0 else md[start:nxt]


def _schrijf_basis(report_dir: Path, review_dir: Path) -> None:
    report_dir.mkdir()
    review_dir.mkdir()
    (report_dir / TREND_FILENAME).write_text(
        json.dumps(_trend()[0]) + "\n", encoding="utf-8",
    )
    (review_dir / "verdicts.jsonl").write_text(
        json.dumps({
            "batch_id": "in", "target": "residual", "span": [0, 5],
            "type": "NL_BSN", "verdict": "lek", "herleidbaarheid": "direct",
            "reviewer": "t",
        }) + "\n",
        encoding="utf-8",
    )


def test_geen_run_zegt_niet_gemeten_zonder_percentage():
    """Zonder run vult het rapport niets in — ook niet uit het quasi-oppervlak."""
    for reid_rows in (None, []):
        rapport = _rapport(reid_rows)
        assert rapport["vraag_b"]["meting"] is None
        assert rapport["vraag_b"]["quasi_oppervlak"] == 1
        md = periode_rapport_markdown(rapport)
        vraag_b = _sectie(md, "Vraag B")
        assert "Het herleidbaarheidsrisico in deze periode is niet gemeten." in vraag_b
        assert "%" not in vraag_b
        assert "niet gemeten" in md
        # Methodiek mag de meting niet als bestaand presenteren.
        methodiek = _sectie(md, "Volume en methodiek")
        assert "niet gemeten" in methodiek


def test_alleen_onvolledige_run_is_ondergrens():
    """Een halve run is een uitkomst, maar mag niet als volledige meting lezen."""
    run = _onvolledig()
    rapport = _rapport([run])
    meting = rapport["vraag_b"]["meting"]
    assert meting is not None
    assert meting["run"] is run
    assert meting["runs"] == 1
    assert meting["onvolledig"] == 1
    assert meting["ondergrens"] is True
    md = periode_rapport_markdown(rapport)
    vraag_b = _sectie(md, "Vraag B")
    assert "ondergrens" in vraag_b
    assert "10.0%" in vraag_b
    assert "niet gemeten" not in md


def test_volledige_run_wint_van_latere_onvolledige():
    """Een afgebroken nacht mag een geslaagde meting niet wegdrukken."""
    volledig = _reid(gemeten_op="2026-09-10")
    later_stuk = _onvolledig(gemeten_op="2026-09-20")
    rapport = _rapport([volledig, later_stuk])
    meting = rapport["vraag_b"]["meting"]
    assert meting["run"] is volledig
    assert meting["run"]["gemeten_op"] == "2026-09-10"
    assert meting["runs"] == 2
    assert meting["onvolledig"] == 1
    assert meting["ondergrens"] is False
    md = periode_rapport_markdown(rapport)
    vraag_b = _sectie(md, "Vraag B")
    assert "46.0%" in vraag_b
    assert "10.0%" not in vraag_b
    assert "Onvolledige runs in deze periode: 1 (van 2)." in vraag_b
    assert "ondergrens" not in vraag_b
    assert "k=1 41.0%" in vraag_b
    assert "Meetlat grok: grok-4.7-build." in vraag_b
    assert "Meetlat codex: gpt-5.6-sol." in vraag_b  # terugval op model_gevraagd
    assert "datumoperator year" in vraag_b
    assert "REDACT_DATE_TIME uit" in vraag_b
    assert "zorgcliënt; grove demografie" in vraag_b
    assert "Drempel: 5." in vraag_b
    assert "synthetische populatie" in vraag_b
    assert "niet gemeten" not in md
    methodiek = _sectie(md, "Volume en methodiek")
    assert "reid.jsonl" in methodiek
    assert "niet gemeten" not in methodiek
    kern = _sectie(md, "Kernuitkomst")
    assert "46.0%" in kern
    assert "niet gemeten" not in kern


def test_runs_buiten_periode_worden_genegeerd():
    binnen = _reid(gemeten_op="2026-09-15")
    ervoor = _reid(gemeten_op="2026-08-31",
                   worst_case={"worst_case_recall": 0.99, "ondergrens": False,
                               "modellen": ["grok"], "dossiers": 500,
                               "herleid_door_minstens_een": 495, "onbeslist": 0})
    erna = _onvolledig(gemeten_op="2026-10-01")
    # Inclusieve randen: sinds en tot tellen mee.
    op_sinds = _reid(gemeten_op="2026-09-01")
    rapport = _rapport([ervoor, op_sinds, binnen, erna])
    meting = rapport["vraag_b"]["meting"]
    assert meting["runs"] == 2
    assert meting["onvolledig"] == 0
    assert meting["run"] is binnen  # later in de periode dan op_sinds

    alleen_buiten = _rapport([ervoor, erna])
    assert alleen_buiten["vraag_b"]["meting"] is None
    md = periode_rapport_markdown(alleen_buiten)
    assert "niet gemeten" in _sectie(md, "Vraag B")
    assert "99.0%" not in md
    assert "10.0%" not in _sectie(md, "Vraag B")


def test_vraag_a_leest_niets_uit_reid():
    """Vraag A en B blijven gescheiden: reid-rijen raken de lek-telling niet."""
    zonder = _rapport(None)
    met = _rapport([_reid(), _onvolledig()])
    assert zonder["vraag_a"] == met["vraag_a"]
    md_zonder = periode_rapport_markdown(zonder)
    md_met = periode_rapport_markdown(met)
    assert _sectie(md_zonder, "Vraag A") == _sectie(md_met, "Vraag A")
    kern_a_zonder = [
        regel for regel in _sectie(md_zonder, "Kernuitkomst").splitlines()
        if "vraag A" in regel
    ]
    kern_a_met = [
        regel for regel in _sectie(md_met, "Kernuitkomst").splitlines()
        if "vraag A" in regel
    ]
    assert kern_a_zonder == kern_a_met
    # De reid-modellen horen niet in vraag A.
    assert "grok-4.7-build" not in _sectie(md_met, "Vraag A")


def test_generate_periode_report_met_en_zonder_reid_jsonl(tmp_path):
    """Ontbrekend bestand is geen run; aanwezig bestand voedt vraag B."""
    report_dir = tmp_path / "reports"
    review_dir = tmp_path / "review"
    _schrijf_basis(report_dir, review_dir)

    zonder, md_zonder = generate_periode_report(
        report_dir=report_dir, review_dir=review_dir,
        sinds=SINDS, tot=TOT,
    )
    assert zonder["vraag_b"]["meting"] is None
    assert "niet gemeten" in _sectie(md_zonder, "Vraag B")
    assert "%" not in _sectie(md_zonder, "Vraag B")

    (report_dir / REID_FILENAME).write_text(
        json.dumps(_reid()) + "\n", encoding="utf-8",
    )
    met, md_met = generate_periode_report(
        report_dir=report_dir, review_dir=review_dir,
        sinds=SINDS, tot=TOT,
    )
    assert met["vraag_b"]["meting"] is not None
    assert met["vraag_b"]["meting"]["run"]["gemeten_op"] == "2026-09-15"
    assert met["vraag_a"] == zonder["vraag_a"]
    vraag_b = _sectie(md_met, "Vraag B")
    assert "46.0%" in vraag_b
    assert "niet gemeten" not in md_met
    assert "synthetische populatie" in vraag_b


def test_regime_onbekend_wordt_zo_genoemd_niet_ingevuld():
    from shadowlab.report import _fmt_regime

    assert _fmt_regime(None).startswith("onbekend")
    tekst = _fmt_regime({"redact_date_time": False, "datumoperator": "geen", "gliner": False})
    assert "volledige datums blijven staan" in tekst and "GLiNER uit" in tekst


def test_regime_toont_drempel_en_welke_rescans_uit_staan():
    from shadowlab.report import _fmt_regime

    tekst = _fmt_regime({
        "redact_date_time": False, "datumoperator": "geen", "gliner": False,
        "score_threshold": 0.4, "caps_rescan": True, "initials_rescan": True,
        "name_extend": False, "urldecode_rescan": True,
    })
    assert "scoredrempel 0.4" in tekst
    assert "uit: naam-uitbreiding" in tekst
    alles_aan = _fmt_regime({"score_threshold": 0.4, "caps_rescan": True,
                             "initials_rescan": True, "name_extend": True,
                             "urldecode_rescan": True})
    assert "alle rescans aan" in alles_aan
