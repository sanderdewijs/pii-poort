"""Report skeleton: Markdown sections, recall n.v.t., trend idempotency."""

from __future__ import annotations

import json
from pathlib import Path

from shadowlab.report import (
    TREND_FILENAME,
    append_trend,
    collect_disagreements,
    generate_reports,
    load_trend_batch_ids,
    redaction_section_lines,
    render_markdown,
    stream_header_line,
    stream_of,
    trend_row,
)


def _summary(**overrides) -> dict:
    base = {
        "batch_id": "shadow-batch-test",
        "timestamp": "2026-07-16T12:00:00+00:00",
        "entries": 2,
        "injections_seen": 2,
        "injections": {
            "total": 2,
            "clean": 1,
            "partial": 0,
            "missed": 1,
            "by_type": {"NL_BSN": 2},
            "by_difficulty": {"plain": 1, "embedded": 1},
        },
        "injection_counts": {
            "clean": 1,
            "partial": 0,
            "missed": 1,
            "by_type": {
                "NL_BSN": {"clean": 1, "partial": 0, "missed": 1},
            },
            "by_difficulty": {
                "plain": {"clean": 0, "partial": 0, "missed": 1},
                "embedded": {"clean": 1, "partial": 0, "missed": 0},
            },
        },
        "redactor_misses": {
            "total": 1,
            "by_type": {"NL_BSN": 1},
            "by_difficulty": {"plain": 1},
        },
        "redactor_partials": {
            "total": 0,
            "by_type": {},
            "by_difficulty": {},
        },
        "layer_catches": {
            "total": 1,
            "missed": 1,
            "partial": 0,
            "by_layer": {"presidio": 1},
            "by_type": {"NL_BSN": 1},
            "by_difficulty": {"plain": 1},
        },
        "residual_count": 1,
        "redactor_recall": 0.5,
        "surface_recall": 0.5,
        "strict_recall": 0.5,
        "analysis_recall": 1.0,
        "layers": ["presidio"],
    }
    base.update(overrides)
    return base


def _legacy_summary(**overrides) -> dict:
    """Pre-partial-classification summary shape (no new keys)."""
    base = {
        "batch_id": "shadow-batch-legacy",
        "timestamp": "2026-07-01T12:00:00+00:00",
        "entries": 2,
        "injections_seen": 2,
        "injections": {
            "total": 2,
            "by_type": {"NL_BSN": 2},
            "by_difficulty": {"plain": 2},
        },
        "redactor_misses": {
            "total": 1,
            "by_type": {"NL_BSN": 1},
            "by_difficulty": {"plain": 1},
        },
        "layer_catches": {
            "total": 1,
            "by_layer": {"presidio": 1},
            "by_type": {"NL_BSN": 1},
            "by_difficulty": {"plain": 1},
        },
        "residual_count": 0,
        "redactor_recall": 0.5,
        "analysis_recall": 1.0,
        "layers": ["presidio"],
    }
    base.update(overrides)
    return base


class TestRenderMarkdown:
    def test_three_sections_and_recalls(self) -> None:
        findings = [
            {
                "kind": "redactor_miss",
                "request_id": "req_1",
                "type": "NL_BSN",
                "surface": "111222333",
                "caught": True,
            },
            {
                "request_id": "req_2",
                "layer": "presidio",
                "type": "PERSON",
                "score": 0.85,
                "snippet": "naam Jan Jansen hier",
                "canary": False,
            },
            {
                "request_id": "req_1",
                "layer": "presidio",
                "type": "NL_BSN",
                "score": 0.75,
                "snippet": "BSN 111222333",
                "canary": True,
                "canary_type": "NL_BSN",
                "difficulty": "plain",
            },
        ]
        md = render_markdown(_summary(), findings)
        assert "# Shadowlab-rapport: shadow-batch-test" in md
        assert "## 1. Canary-recall" in md
        assert "## 2. Residuals" in md
        assert "## 3. Disagreements" in md
        assert "## 4. Redactiebeslissingen" in md
        assert "## 5. Gate-ijkpunt" in md
        assert "Strikte recall (volledig schoon)" in md
        assert "Substring-recall (oude definitie)" in md
        assert "50.0%" in md  # both recalls at 50%
        assert "100.0%" in md  # analysis-recall
        assert "| Schoon |" in md or "Schoon |" in md
        assert "Deels" in md
        assert "Gemist" in md
        assert "Jan Jansen" in md  # residual snippet
        assert "één analysecelaag" in md or "een analysecelaag" in md
        assert "bovengrens" in md

    def test_legacy_summary_without_new_keys(self) -> None:
        """Old summaries must still render (strict_recall missing → n.v.t.)."""
        md = render_markdown(_legacy_summary(), [])
        assert "Strikte recall (volledig schoon)" in md
        assert "Substring-recall (oude definitie)" in md
        assert "50.0%" in md  # surface via redactor_recall
        assert "n.v.t." in md  # strict_recall absent
        assert "| Schoon |" in md or "Schoon |" in md
        assert "NL_BSN" in md

    def test_partial_columns_in_per_type_table(self) -> None:
        summary = _summary(
            injections={
                "total": 3,
                "clean": 1,
                "partial": 1,
                "missed": 1,
                "by_type": {"PERSON": 2, "ADDRESS": 1},
                "by_difficulty": {"plain": 3},
            },
            injection_counts={
                "clean": 1,
                "partial": 1,
                "missed": 1,
                "by_type": {
                    "PERSON": {"clean": 1, "partial": 1, "missed": 0},
                    "ADDRESS": {"clean": 0, "partial": 0, "missed": 1},
                },
                "by_difficulty": {
                    "plain": {"clean": 1, "partial": 1, "missed": 1},
                },
            },
            redactor_misses={
                "total": 1,
                "by_type": {"ADDRESS": 1},
                "by_difficulty": {"plain": 1},
            },
            redactor_partials={
                "total": 1,
                "by_type": {"PERSON": 1},
                "by_difficulty": {"plain": 1},
            },
            surface_recall=2 / 3,
            redactor_recall=2 / 3,
            strict_recall=1 / 3,
            analysis_recall=0.5,
            layer_catches={
                "total": 1,
                "missed": 0,
                "partial": 1,
                "by_layer": {"presidio": 1},
                "by_type": {"PERSON": 1},
                "by_difficulty": {"plain": 1},
            },
        )
        md = render_markdown(summary, [])
        assert "33.3%" in md  # strict
        assert "66.7%" in md  # surface
        # Table headers include schoon/deels/gemist
        assert "Schoon" in md and "Deels" in md and "Gemist" in md
        assert "PERSON" in md and "ADDRESS" in md

    def test_zero_denominator_is_nvt(self) -> None:
        summary = _summary(
            injections_seen=0,
            injections={
                "total": 0,
                "clean": 0,
                "partial": 0,
                "missed": 0,
                "by_type": {},
                "by_difficulty": {},
            },
            injection_counts={
                "clean": 0,
                "partial": 0,
                "missed": 0,
                "by_type": {},
                "by_difficulty": {},
            },
            redactor_misses={"total": 0, "by_type": {}, "by_difficulty": {}},
            redactor_partials={"total": 0, "by_type": {}, "by_difficulty": {}},
            layer_catches={
                "total": 0,
                "by_layer": {},
                "by_type": {},
                "by_difficulty": {},
            },
            redactor_recall=None,
            surface_recall=None,
            strict_recall=None,
            analysis_recall=None,
            residual_count=0,
        )
        md = render_markdown(summary, [])
        assert "n.v.t." in md
        assert "Geen residuals" in md or "geen residuals" in md.lower()

    def test_multi_layer_disagreements_section(self) -> None:
        findings = [
            {
                "request_id": "req_1",
                "layer": "presidio",
                "type": "NL_BSN",
                "start": 0,
                "end": 9,
                "score": 0.8,
                "snippet": "111222333",
                "canary": True,
            },
            {
                "request_id": "req_1",
                "layer": "gliner",
                "type": "ADDRESS",
                "start": 40,
                "end": 52,
                "score": 0.91,
                "snippet": "op Kerkstraat 8 te",
                "canary": False,
            },
            {
                "request_id": "req_1",
                "layer": "gliner",
                "type": "NL_BSN",
                "start": 0,
                "end": 9,
                "score": 0.7,
                "snippet": "111222333",
                "canary": True,
            },
        ]
        summary = _summary(layers=["presidio", "gliner"])
        md = render_markdown(summary, findings)
        assert "## 3. Disagreements" in md
        assert "één analysecelaag" not in md
        assert "### gliner" in md
        assert "Kerkstraat" in md
        # BSN spans overlap across layers → not a disagreement
        # Only ADDRESS (unique to gliner) appears under disagreements.
        assert "ADDRESS" in md

    def test_collect_disagreements_empty_for_single_layer(self) -> None:
        findings = [
            {
                "request_id": "r",
                "layer": "presidio",
                "type": "PERSON",
                "start": 0,
                "end": 5,
                "snippet": "x",
            }
        ]
        assert collect_disagreements(findings, ["presidio"]) == {}


class TestTrend:
    def test_append_is_idempotent(self, tmp_path: Path) -> None:
        report_dir = tmp_path / "reports"
        summary = _summary()
        assert append_trend(summary, report_dir) is True
        assert append_trend(summary, report_dir) is False  # skip
        trend_path = report_dir / TREND_FILENAME
        lines = trend_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        row = json.loads(lines[0])
        assert row["batch_id"] == "shadow-batch-test"
        assert row["redactor_recall"] == 0.5
        assert row["surface_recall"] == 0.5
        assert row["strict_recall"] == 0.5
        assert row["analysis_recall"] == 1.0
        assert row["residual_count"] == 1
        assert row["entries"] == 2

    def test_force_rewrites_trend_row(self, tmp_path: Path) -> None:
        report_dir = tmp_path / "reports"
        summary = _summary(residual_count=1)
        append_trend(summary, report_dir)
        updated = _summary(
            residual_count=9,
            redactor_recall=0.25,
            surface_recall=0.25,
            strict_recall=0.1,
        )
        assert append_trend(updated, report_dir, force=True) is True
        rows = [
            json.loads(line)
            for line in (report_dir / TREND_FILENAME)
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        assert len(rows) == 1
        assert rows[0]["residual_count"] == 9
        assert rows[0]["redactor_recall"] == 0.25
        assert rows[0]["strict_recall"] == 0.1

    def test_null_recalls_in_trend(self, tmp_path: Path) -> None:
        summary = _summary(
            redactor_recall=None,
            surface_recall=None,
            strict_recall=None,
            analysis_recall=None,
        )
        row = trend_row(summary)
        assert row["redactor_recall"] is None
        assert row["strict_recall"] is None
        assert row["analysis_recall"] is None
        append_trend(summary, tmp_path)
        stored = json.loads((tmp_path / TREND_FILENAME).read_text().splitlines()[0])
        assert stored["redactor_recall"] is None
        assert stored["strict_recall"] is None
        assert stored["analysis_recall"] is None

    def test_legacy_summary_strict_recall_null_in_trend(self) -> None:
        row = trend_row(_legacy_summary())
        assert row["redactor_recall"] == 0.5
        assert row["surface_recall"] == 0.5  # falls back to redactor_recall
        assert row["strict_recall"] is None


class TestGenerateReports:
    def test_writes_markdown_and_trend(self, tmp_path: Path) -> None:
        findings_dir = tmp_path / "findings"
        report_dir = tmp_path / "reports"
        findings_dir.mkdir()
        batch_id = "shadow-batch-20260716T100000Z"
        summary = _summary(batch_id=batch_id)
        (findings_dir / f"summary-{batch_id}.json").write_text(
            json.dumps(summary), encoding="utf-8"
        )
        (findings_dir / f"findings-{batch_id}.jsonl").write_text(
            json.dumps(
                {
                    "request_id": "req_r",
                    "layer": "presidio",
                    "type": "EMAIL_ADDRESS",
                    "score": 0.9,
                    "snippet": "a@example.nl",
                    "canary": False,
                }
            )
            + "\n",
            encoding="utf-8",
        )

        first = generate_reports(findings_dir, report_dir)
        assert first["batches"] == 1
        assert first["trend_appended"] == 1
        assert first["trend_skipped"] == 0
        report_path = report_dir / f"report-{batch_id}.md"
        assert report_path.is_file()
        body = report_path.read_text(encoding="utf-8")
        assert "Canary-recall" in body
        assert "a@example.nl" in body

        second = generate_reports(findings_dir, report_dir)
        assert second["trend_appended"] == 0
        assert second["trend_skipped"] == 1
        assert len(load_trend_batch_ids(report_dir / TREND_FILENAME)) == 1


class TestRecordTimestampColumn:
    """De verwerkingstijd staat in de kop en in beide residualtabellen.

    Zonder deze kolom leest een residual uit een record dat vóór de laatste
    uitrol is verwerkt als een verse regressie — precies de verwarring die
    de aanleiding was.
    """

    def _residual(self, **overrides) -> dict:
        base = {
            "request_id": "req_oud",
            "record_timestamp": "2026-08-07 16:36:45",
            "layer": "presidio",
            "type": "ADDRESS",
            "score": 0.6,
            "start": 10,
            "end": 24,
            "snippet": "Dorpsstraat 12",
            "canary": False,
        }
        base.update(overrides)
        return base

    def test_header_shows_the_batch_window(self) -> None:
        md = render_markdown(
            _summary(
                record_window={
                    "first": "2026-08-04 11:55:15",
                    "last": "2026-08-08 09:44:54",
                }
            ),
            [],
        )
        assert "Door de redactor verwerkt: 2026-08-04 11:55 .. 2026-08-08 09:44" in md

    def test_all_residuals_table_has_the_column(self) -> None:
        md = render_markdown(_summary(), [self._residual()])
        assert "| request_id | verwerkt | laag | type |" in md
        assert "2026-08-07 16:36" in md

    def test_corroborated_table_has_the_column(self) -> None:
        summary = _summary(layers=["presidio", "gliner"])
        findings = [
            self._residual(),
            self._residual(layer="gliner", score=0.8),
        ]
        md = render_markdown(summary, findings)
        assert "| request_id | verwerkt | lagen | zelfde type |" in md
        # De plek is door twee lagen gezien, dus staat hij in 2a én 2b.
        assert md.count("2026-08-07 16:36") >= 2

    def test_seconds_are_dropped_but_the_hour_survives(self) -> None:
        """Datum alleen is te grof: een uitrol valt midden op een werkdag."""
        md = render_markdown(_summary(), [self._residual(record_timestamp="2026-08-08 09:44:54")])
        assert "2026-08-08 09:44" in md
        assert "09:44:54" not in md

    def test_findings_from_before_this_column_render_an_empty_cell(self) -> None:
        """Oude findings dragen het veld niet en mogen niet laten struikelen."""
        finding = self._residual()
        del finding["record_timestamp"]
        md = render_markdown(_legacy_summary(residual_count=1), [finding])
        assert "Dorpsstraat 12" in md
        assert "Door de redactor verwerkt:" not in md

    def test_trend_row_carries_the_window(self) -> None:
        row = trend_row(
            _summary(
                record_window={
                    "first": "2026-08-04 11:55:15",
                    "last": "2026-08-08 09:44:54",
                }
            )
        )
        assert row["record_first"] == "2026-08-04 11:55:15"
        assert row["record_last"] == "2026-08-08 09:44:54"

    def test_trend_row_without_window_keeps_the_keys_null(self) -> None:
        row = trend_row(_legacy_summary())
        assert row["record_first"] is None
        assert row["record_last"] is None


def _productie_summary(**overrides) -> dict:
    """Steekproefbatch: echte records, geen canaries, dus geen recall."""
    base = _summary(
        batch_id="shadow-batch-productie",
        entries=9,
        injections_seen=0,
        injections={
            "total": 0,
            "clean": 0,
            "partial": 0,
            "missed": 0,
            "by_type": {},
            "by_difficulty": {},
        },
        injection_counts={
            "clean": 0,
            "partial": 0,
            "missed": 0,
            "by_type": {},
            "by_difficulty": {},
        },
        redactor_misses={"total": 0, "by_type": {}, "by_difficulty": {}},
        redactor_partials={"total": 0, "by_type": {}, "by_difficulty": {}},
        layer_catches={
            "total": 0,
            "by_layer": {},
            "by_type": {},
            "by_difficulty": {},
        },
        redactor_recall=None,
        surface_recall=None,
        strict_recall=None,
        analysis_recall=None,
        residual_count=1,
        stream="productie",
        stream_counts={"canary": 0, "productie": 9},
        sources={"demo-app": 9},
    )
    base.update(overrides)
    return base


def _residual(request_id: str = "req_p", source: str = "demo-app") -> dict:
    return {
        "request_id": request_id,
        "layer": "presidio",
        "type": "PERSON",
        "score": 0.9,
        "snippet": "mevrouw Jansen belde",
        "canary": False,
        "source": source,
        "start": 8,
        "end": 14,
    }


class TestStroomInHetRapport:
    """Welke stroom dit rapport beschrijft, zonder dat de lezer moet raden."""

    def test_canary_toont_stroom_in_titel_en_kop(self) -> None:
        md = render_markdown(
            _summary(
                stream="canary",
                stream_counts={"canary": 300, "productie": 0},
                sources={"shadowlab-canary": 300},
            ),
            [],
        )
        assert md.startswith("# Shadowlab-rapport: shadow-batch-test (canary)")
        assert "Stroom: **Canary**" in md
        assert "300 records" in md
        assert "bron: shadowlab-canary" in md

    def test_productie_toont_stroom_in_titel_en_kop(self) -> None:
        md = render_markdown(_productie_summary(), [_residual()])
        assert md.startswith(
            "# Shadowlab-rapport: shadow-batch-productie (productie)"
        )
        assert "Stroom: **Productie**" in md
        assert "9 records; bron: demo-app" in md

    def test_productie_laat_de_lege_uitsplitsingen_weg(self) -> None:
        """Drie tabellen met een streepje en nullen lezen als een mislukte meting."""
        md = render_markdown(_productie_summary(), [_residual()])
        assert "### Per type" not in md
        assert "### Per moeilijkheid" not in md
        assert "### Vangnet per laag" not in md
        assert "Deze batch bevat geen canaries" in md
        # De metriektabel zelf blijft staan: nul injecties is óók een uitkomst.
        assert "| Geïnjecteerde canaries | 0 |" in md
        assert "n.v.t." in md

    def test_canary_houdt_de_uitsplitsingen(self) -> None:
        md = render_markdown(_summary(stream="canary"), [])
        assert "### Per type" in md
        assert "### Per moeilijkheid" in md
        assert "### Vangnet per laag" in md

    def test_residual_lead_verschilt_per_stroom(self) -> None:
        canary = render_markdown(
            _summary(stream="canary", residual_count=83), [_residual()]
        )
        productie = render_markdown(_productie_summary(), [_residual()])
        assert "synthetische canary-tekst" in canary
        assert "echte reviewlijst staat in het productierapport" in canary
        assert "échte productietekst" in productie
        assert "dit is de reviewlijst" in productie

    def test_gemengde_batch_krijgt_een_bronkolom(self) -> None:
        summary = _productie_summary(
            stream="gemengd",
            stream_counts={"canary": 2, "productie": 1},
            sources={"demo-app": 1, "shadowlab-canary": 2},
            layers=["presidio", "gliner"],
            residual_count=2,
        )
        findings = [
            _residual("req_p", source="demo-app"),
            _residual("req_c", source="shadowlab-canary"),
        ]
        md = render_markdown(summary, findings)
        assert "Stroom: **Gemengd**" in md
        assert "2 canary-records, 1 productierecord" in md
        assert "| request_id | verwerkt | bron | laag |" in md
        assert "| demo-app " in md
        assert "| shadowlab-canary " in md

    def test_enkele_stroom_krijgt_geen_bronkolom(self) -> None:
        md = render_markdown(_productie_summary(), [_residual()])
        assert "| bron |" not in md


class TestStroomTerugvalOpOudeSamenvattingen:
    """Batches van vóór de stroomkolom: afleiden waar het hard kan, anders eerlijk niets."""

    def test_injecties_bewijzen_een_canarybatch(self) -> None:
        assert stream_of(_legacy_summary()) == "canary"
        assert "geanalyseerd vóór de stroomkolom" in stream_header_line(
            _legacy_summary()
        )

    def test_nul_injecties_bewijst_geen_productie(self) -> None:
        summary = _legacy_summary(
            injections_seen=0,
            injections={"total": 0, "by_type": {}, "by_difficulty": {}},
        )
        assert stream_of(summary) == "onbekend"
        md = render_markdown(summary, [_residual()])
        assert "Stroom: **Onbekend**" in md
        assert "Behandel de lijst als productie" in md


class TestStroomInDeTrend:
    def test_trend_row_draagt_de_stroom(self) -> None:
        row = trend_row(_productie_summary())
        assert row["stream"] == "productie"
        assert row["canary_records"] == 0
        assert row["production_records"] == 9

    def test_oude_samenvatting_houdt_de_sleutels(self) -> None:
        row = trend_row(_legacy_summary())
        assert row["stream"] == "canary"
        assert row["canary_records"] is None
        assert row["production_records"] is None


class TestAchterafVastgesteldeStroom:
    """Een gereconstrueerd label mag niet lezen als een gemeten label."""

    def test_kop_noemt_de_backfill(self) -> None:
        md = render_markdown(
            _productie_summary(
                stream_backfilled=True,
                stream_counts={},
                sources={},
            ),
            [_residual()],
        )
        assert (
            "Stroom: **Productie** — echte gegevens uit het shadow-log "
            "(achteraf vastgesteld uit de canary-manifesten)" in md
        )

    def test_trend_draagt_de_herkomst_van_het_label(self) -> None:
        row = trend_row(_productie_summary(stream_backfilled=True))
        assert row["stream"] == "productie"
        assert row["stream_backfilled"] is True

    def test_gemeten_stroom_krijgt_de_sleutel_niet(self) -> None:
        """Afwezig betekent 'uit het bronveld gelezen' — geen null in elke regel."""
        assert "stream_backfilled" not in trend_row(_productie_summary())


# ------------------------------------------------------- sectie 5: ijkpunt


def _benchmark(**overrides) -> dict:
    base = {
        "kind": "gate-benchmark",
        "timestamp": "2026-08-18T09:00:00+00:00",
        "layers": ["presidio", "gliner", "ollama"],
        "fixtures": 130,
        "stack": {
            "hard": 30,
            "detected": 30,
            "routed": 30,
            "hard_degraded": 0,
            "clean": 100,
            "clean_flagged": 26,
            "clean_degraded": 0,
            "clean_scored": 100,
            "gate_recall": 1.0,
            "gate_recall_ci": [0.8858, 1.0],
            "routing_recall": 1.0,
            "false_positive_rate": 0.26,
            "false_positive_rate_ci": [0.18, 0.35],
        },
        "per_layer": {
            "ollama": {"gate_recall": 0.8667, "gate_recall_ci": [0.7, 0.95], "routing_recall": 0.9, "false_positive_rate": 0.2},
        },
        "evidence": {
            "target_miss_rate": 0.001,
            "trials_needed": 3000,
            "trials_have": 30,
            "trials_short": 2970,
            "clean_sweep": True,
        },
        "missed_by_type": {},
    }
    base.update(overrides)
    return base


def test_gate_section_states_it_is_not_this_batch() -> None:
    """Het ijkpunt komt van de vaste set, niet van de nacht die je leest."""
    report = render_markdown(_summary(), [], _benchmark())

    assert "## 5. Gate-ijkpunt" in report
    assert "**niet op deze batch**" in report


def test_gate_section_is_explicit_when_no_benchmark_exists() -> None:
    """Weglaten zou lezen als een rapport waarin de vraag niet bestaat."""
    report = render_markdown(_summary(), [])

    assert "## 5. Gate-ijkpunt" in report
    assert "Nog geen ijkrun beschikbaar" in report
    assert "shadowlab gate-bench" in report


def test_gate_section_reports_the_count_that_is_still_missing() -> None:
    """Een percentage nodigt uit tot 'dus het werkt'; het aantal doet dat niet."""
    report = render_markdown(_summary(), [], _benchmark())

    assert "2970" in report
    assert "niet 100%" in report


def test_gate_section_shows_the_single_layer_next_to_the_stack() -> None:
    report = render_markdown(_summary(), [], _benchmark())

    assert "ollama alleen" in report
    assert "86.7%" in report


def test_gate_section_warns_when_the_benchmark_used_other_layers() -> None:
    summary = _summary(layers=["presidio"])

    report = render_markdown(summary, [], _benchmark())

    assert "andere lagen dan deze batch" in report


def test_gate_section_flags_degraded_fixtures() -> None:
    bench = _benchmark()
    bench["stack"] = {**bench["stack"], "hard_degraded": 2}

    report = render_markdown(_summary(), [], bench)

    assert "liep minstens één laag" in report


def test_generate_reports_embeds_the_latest_benchmark(tmp_path: Path) -> None:
    findings_dir = tmp_path / "findings"
    report_dir = tmp_path / "reports"
    findings_dir.mkdir()
    report_dir.mkdir()
    summary = _summary()
    (findings_dir / f"summary-{summary['batch_id']}.json").write_text(
        json.dumps(summary), encoding="utf-8"
    )
    (findings_dir / f"findings-{summary['batch_id']}.jsonl").write_text(
        "", encoding="utf-8"
    )
    (report_dir / "gate-benchmark-20260818T090000Z.json").write_text(
        json.dumps(_benchmark()), encoding="utf-8"
    )

    result = generate_reports(findings_dir, report_dir)

    assert result["benchmark"] == "2026-08-18T09:00:00+00:00"
    report = (report_dir / f"report-{summary['batch_id']}.md").read_text(encoding="utf-8")
    assert "## 5. Gate-ijkpunt" in report


def _redactions_summary(**overrides) -> dict:
    base = {
        "total": 2,
        "unaligned_records": 0,
        "by_recognizer": {"SpacyRecognizer": 2},
        "by_type": {"PERSON": 2},
        "by_layer": {"ner": 2},
        "by_score_bucket": {
            "0.0-0.6": 1,
            "0.6-0.7": 0,
            "0.7-0.8": 0,
            "0.8-0.9": 1,
            "0.9-1.0": 0,
        },
    }
    base.update(overrides)
    return base


def _redaction_finding(**overrides) -> dict:
    base = {
        "kind": "redaction",
        "request_id": "req_r",
        "record_timestamp": "2026-08-08 09:44:54",
        "source": "demo-app",
        "type": "PERSON",
        "layer": "ner",
        "score": 0.55,
        "recognizer": "SpacyRecognizer",
        "token_start": 8,
        "token_end": 22,
        "snippet": "Geachte #############, tot",
        "canary": False,
    }
    base.update(overrides)
    return base


class TestRedactiebeslissingen:
    """Sectie 4 toont wat de redactor wegnam; de gate schuift naar 5.

    Waarom dit ertoe doet: zonder deze sectie blijft over-redactie
    onzichtbaar in het nachtrapport, terwijl de data al in de batch zit.
    """

    def test_rapport_rendert_de_recognizer_tabel_en_gate_is_sectie_5(self) -> None:
        findings = [
            _redaction_finding(),
            _redaction_finding(
                request_id="req_r2",
                score=0.85,
                snippet="mevrouw ############# belde",
            ),
        ]
        md = render_markdown(
            _productie_summary(redactions=_redactions_summary()), findings
        )
        assert "## 4. Redactiebeslissingen" in md
        assert "## 5. Gate-ijkpunt" in md
        assert "| recognizer | aantal | typen | score min–max |" in md
        assert "| SpacyRecognizer | 2 | PERSON | 0.55–0.85 |" in md
        assert "Geachte" in md
        assert "andere foutrichting" in md

    def test_canary_stroom_krijgt_geen_reviewtabel(self) -> None:
        """Over-redactie in verzonnen tekst is geen reviewwerk."""
        md = render_markdown(
            _summary(stream="canary", redactions=_redactions_summary()),
            [_redaction_finding(canary=True, source="shadowlab-canary")],
        )
        assert "| recognizer | aantal |" in md
        assert "niet te beoordelen" in md
        assert "| request_id | verwerkt | type | laag | recognizer |" not in md

    def test_unaligned_wordt_expliciet_gemeld(self) -> None:
        md = render_markdown(
            _productie_summary(
                redactions=_redactions_summary(total=0, unaligned_records=1)
            ),
            [],
        )
        assert "niet uitgelijnd" in md
        assert "1 record had" in md

    def test_geen_redacties_zegt_dat(self) -> None:
        md = render_markdown(_productie_summary(), [])
        assert "Geen redactiebeslissingen in deze batch." in md

    def test_redaction_kind_is_geen_residual(self) -> None:
        """Een redactiebeslissing mag niet in de residual-tabel belanden."""
        md = render_markdown(
            _productie_summary(residual_count=0, redactions=_redactions_summary(total=1)),
            [_redaction_finding()],
        )
        assert "Geen residuals" in md or "geen residuals" in md.lower()
        # De snippet hoort in sectie 4, niet in de residual-tabel van sectie 2.
        residual_block = md.split("## 3. Disagreements")[0]
        assert "Geachte #############" not in residual_block


def test_redaction_review_marks_which_token_is_the_subject() -> None:
    """Twee redacties dicht bij elkaar renderen allebei als ####.

    Zonder markering zegt de rij niet welke van de twee hij beschrijft, en
    keurt de reviewer het verkeerde token goed.
    """
    from shadowlab.report import _mark_redaction_subject

    # snippet() knipt op start-30; bij start=40 begint het onderwerp op 30.
    text = "a" * 30 + "####" + "b" * 10
    marked = _mark_redaction_subject(text, 40, 44)

    assert marked == "a" * 30 + "»####«" + "b" * 10


def test_redaction_subject_marker_survives_a_snippet_at_the_start() -> None:
    """Bij start < radius knipt snippet() niet af en verschuift de offset mee."""
    from shadowlab.report import _mark_redaction_subject

    assert _mark_redaction_subject("####rest", 0, 4) == "»####«rest"


def test_redaction_subject_marker_leaves_impossible_offsets_alone() -> None:
    """Liever ongemarkeerd dan een marker op de verkeerde plek."""
    from shadowlab.report import _mark_redaction_subject

    assert _mark_redaction_subject("kort", 500, 900) == "kort"


# ------------------------------------------------- omslagpunten in het rapport
#
# Zie shadowlab/deploys.py. De markering moet verschijnen waar ze
# iets verklaart en wegblijven waar ze dat niet doet — een regel die elke nacht
# onder elk canary-rapport staat, wordt niet meer gelezen.

_OMSLAG = [
    {
        "ts": "2026-09-21T12:00:00Z",
        "rev": "abc1234",
        "note": "cliënt als CLIENT",
        "vps": True,
        "omslag": True,
        "omslag_note": "het type zit in de HMAC",
        "token_types": {"PERSON": "CLIENT"},
    }
]


def _omslag_summary(first: str, last: str) -> dict:
    return {
        "batch_id": "shadow-batch-20260925T000000Z",
        "timestamp": "2026-09-25T00:00:00Z",
        "stream": "productie",
        "entries": 10,
        "record_window": {"first": first, "last": last},
        "stream_counts": {"canary": 0, "productie": 10},
    }


def test_omslagregel_staat_in_een_productierapport() -> None:
    summary = _omslag_summary("2026-09-20T00:00:00Z", "2026-09-22T00:00:00Z")
    md = render_markdown(summary, [], None, None, _OMSLAG)
    assert "Omslag: **gemengd**" in md
    assert "`PERSON` → `CLIENT`" in md


def test_omslagregel_blijft_weg_bij_canary() -> None:
    """De canary-runner stuurt geen known_entities, dus de omslag raakt hem niet."""
    summary = {
        "batch_id": "shadow-batch-20260925T000000Z",
        "timestamp": "2026-09-25T00:00:00Z",
        "stream": "canary",
        "entries": 25,
        "record_window": {
            "first": "2026-09-20T00:00:00Z",
            "last": "2026-09-22T00:00:00Z",
        },
    }
    assert "Omslag:" not in render_markdown(summary, [], None, None, _OMSLAG)


def test_omslagregel_blijft_weg_zonder_register() -> None:
    summary = _omslag_summary("2026-09-20T00:00:00Z", "2026-09-22T00:00:00Z")
    assert "Omslag:" not in render_markdown(summary, [], None, None, None)


def test_sectie_vier_waarschuwt_alleen_waar_het_type_verschuift() -> None:
    voor = _omslag_summary("2026-09-01T00:00:00Z", "2026-09-02T00:00:00Z")
    na = _omslag_summary("2026-09-22T00:00:00Z", "2026-09-23T00:00:00Z")
    assert "**Let op:** Deze batch ligt ná" not in "\n".join(
        redaction_section_lines(voor, [], _OMSLAG)
    )
    assert "**Let op:** Deze batch ligt ná" in "\n".join(
        redaction_section_lines(na, [], _OMSLAG)
    )


def test_trendregel_draagt_de_epoch_alleen_als_er_een_grens_is() -> None:
    """Zonder omslagpunt hoort er geen sleutel in de regel te staan.

    Zelfde afspraak als ``stream_backfilled``: een veld dat alleen meldt dat er
    niets aan de hand is, vult elke toekomstige regel met ruis.
    """
    summary = _omslag_summary("2026-09-22T00:00:00Z", "2026-09-23T00:00:00Z")
    assert trend_row(summary, _OMSLAG)["token_epoch"] == "na"
    assert "token_epoch" not in trend_row(summary)
