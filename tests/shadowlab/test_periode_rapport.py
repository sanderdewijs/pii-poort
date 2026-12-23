"""Guardtests voor de periode-aggregatie (``report-periode``).

De afspraken: vraag A (directe
lekken) en vraag B (quasi-oppervlak) strikt gescheiden, recall met CI uit de
gepoolde canary-tellingen, en trend.jsonl draagt die tellingen zodat het na een
prune nog kan.
"""

from __future__ import annotations

from datetime import date
from itertools import count

from shadowlab.report import (
    periode_canary_recall,
    periode_directe_lekken,
    periode_quasi_oppervlak,
    periode_rapport,
    periode_rapport_markdown,
    periode_trend,
    trend_row,
)


def test_trend_row_draagt_injectietellingen_alleen_bij_canary():
    canary = trend_row({
        "batch_id": "b-canary", "entries": 45,
        "injections": {"total": 81, "clean": 74, "partial": 3, "missed": 4},
    })
    productie = trend_row({"batch_id": "b-prod", "entries": 6})
    assert canary["injections"] == {"total": 81, "clean": 74, "partial": 3, "missed": 4}
    assert "injections" not in productie  # geen sleutel met nullen


def test_periode_trend_filtert_op_verwerkingsmoment():
    rows = [
        {"batch_id": "in", "record_last": "2026-09-10 12:00:00"},
        {"batch_id": "voor", "record_last": "2026-08-01 12:00:00"},
        {"batch_id": "na", "record_last": "2026-10-05 12:00:00"},
    ]
    keep = periode_trend(rows, date(2026, 9, 1), date(2026, 9, 30))
    assert [r["batch_id"] for r in keep] == ["in"]


def test_gepoolde_recall_met_wilson_ci():
    rows = [
        {"injections": {"total": 80, "clean": 74, "partial": 3, "missed": 3}},
        {"injections": {"total": 20, "clean": 20, "partial": 0, "missed": 0}},
    ]
    r = periode_canary_recall(rows)
    assert r["total"] == 100 and r["clean"] == 94
    assert abs(r["strict_recall"] - 0.94) < 1e-9
    lo, hi = r["ci95"]
    assert 0.0 < lo < 0.94 < hi < 1.0  # Wilson blijft binnen [0,1]


def test_recall_none_zonder_tellingen():
    assert periode_canary_recall([{"strict_recall": 0.9}]) is None  # oude rij, geen tellingen


_plek = count()


def _v(batch, verdict, type_, herl=None, **extra):
    # Elke regel een eigen plek, zoals in het echte grootboek; zonder span
    # vallen ze in latest_verdicts samen tot één oordeel.
    n = next(_plek)
    row = {
        "batch_id": batch, "request_id": "r", "target": "residual",
        "span": [n, n + 1], "reviewed_at": "2026-10-01T00:00:00+00:00",
        "verdict": verdict, "type": type_, "herleidbaarheid": herl,
    }
    row.update(extra)
    return row


def test_naam_van_derde_telt_niet_in_vraag_a_maar_wordt_wel_gemeld():
    verdicts = [
        _v("in", "lek", "PERSON", "zwak", rol="cliënt"),
        _v("in", "lek", "PERSON", "zwak", rol="derde"),
        _v("in", "lek", "PERSON"),  # geen rol → conservatief cliënt
    ]
    res = periode_directe_lekken(verdicts, {"in"})
    assert res["per_laag"]["totaal"] == 2
    assert res["derden"] == 1


def test_herzien_oordeel_telt_een_keer():
    eerst = _v("in", "vals_alarm", "DATE_TIME", "geen")
    herzien = dict(eerst, herleidbaarheid="quasi", reviewed_at="2026-10-15T00:00:00+00:00")
    nog_eens = dict(herzien, reviewed_at="2026-10-16T00:00:00+00:00")
    assert periode_quasi_oppervlak([eerst, herzien, nog_eens], {"in"}) == 1
    lek = _v("in", "lek", "PERSON", "zwak")
    lek2 = dict(lek, reviewed_at="2026-10-15T00:00:00+00:00")
    assert periode_directe_lekken([lek, lek2], {"in"})["per_laag"]["totaal"] == 1


def test_vraag_a_telt_alleen_directe_lekken_in_de_periode():
    verdicts = [
        _v("in", "lek", "NL_BSN", "direct"),
        _v("in", "lek", "PERSON", "zwak"),
        _v("in", "lek", "PERSON"),                 # onbepaald via type-terugval
        _v("in", "vals_alarm", "DATE_TIME", "quasi"),  # geen lek
        _v("in", "lek", "DATE_TIME", "quasi"),     # lek maar quasi → telt niet
        _v("buiten", "lek", "NL_BSN", "direct"),   # andere periode
    ]
    res = periode_directe_lekken(verdicts, {"in"})
    assert res["per_laag"] == {"direct": 1, "zwak": 1, "onbepaald": 1, "totaal": 3}


def test_vraag_b_telt_quasi_in_de_periode():
    verdicts = [
        _v("in", "vals_alarm", "DATE_TIME", "quasi"),
        _v("in", "vals_alarm", "LOCATION", "quasi"),
        _v("in", "vals_alarm", "PERSON", "geen"),
        _v("buiten", "vals_alarm", "DATE_TIME", "quasi"),
    ]
    assert periode_quasi_oppervlak(verdicts, {"in"}) == 2


def test_rapport_scheidt_de_twee_vragen_en_rendert():
    trend_rows = [
        {"batch_id": "in", "record_last": "2026-09-10 12:00:00",
         "production_records": 6,
         "injections": {"total": 80, "clean": 76, "partial": 2, "missed": 2}},
    ]
    verdicts = [
        _v("in", "lek", "NL_BSN", "direct"),
        _v("in", "vals_alarm", "DATE_TIME", "quasi"),
    ]
    rapport = periode_rapport(trend_rows, verdicts, sinds=date(2026, 9, 1), tot=date(2026, 9, 30))
    assert rapport["vraag_a"]["lekken"]["per_laag"]["direct"] == 1
    assert rapport["vraag_b"]["quasi_oppervlak"] == 1
    md = periode_rapport_markdown(rapport)
    assert "\n" in md and "\\n" not in md          # echte newlines, geen letterlijke
    assert "Vraag A" in md and "Vraag B" in md      # twee gescheiden secties
    assert "Kernuitkomst" in md


def test_generate_periode_report_leest_trend_en_grootboek(tmp_path):
    import json
    from datetime import date

    from shadowlab.report import generate_periode_report

    report_dir = tmp_path / "reports"
    review_dir = tmp_path / "review"
    report_dir.mkdir()
    review_dir.mkdir()
    (report_dir / "trend.jsonl").write_text(
        json.dumps({"batch_id": "in", "record_last": "2026-09-10 12:00:00",
                    "production_records": 6,
                    "injections": {"total": 80, "clean": 76, "partial": 2, "missed": 2}}) + "\n",
        encoding="utf-8",
    )
    (review_dir / "verdicts.jsonl").write_text(
        json.dumps({"batch_id": "in", "target": "residual", "span": [0, 5],
                    "type": "NL_BSN", "verdict": "lek", "herleidbaarheid": "direct",
                    "reviewer": "t"}) + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "periode.md"
    rapport, md = generate_periode_report(
        report_dir=report_dir, review_dir=review_dir,
        sinds=date(2026, 9, 1), tot=date(2026, 9, 30), out_path=out,
    )
    assert rapport["vraag_a"]["lekken"]["per_laag"]["direct"] == 1
    assert out.read_text(encoding="utf-8") == md
    assert "Kernuitkomst" in md
