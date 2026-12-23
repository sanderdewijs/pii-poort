"""Bewaartermijn: leeftijd uit de batchdatum, niet uit de wijzigingstijd.

Aanleiding: de opruiming stond als ``find -mtime +N -delete`` in
een shellscript, maar de rapportstap herschrijft elke run álle
rapporten. Hun mtime sprong daardoor dagelijks naar vandaag en ze verliepen
nooit — juist de bestanden met snippets van gelekte fragmenten.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from shadowlab.__main__ import main
from shadowlab.retention import batch_timestamp, prune

NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=UTC)


def make(directory: Path, name: str, *, mtime: datetime | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("x", encoding="utf-8")
    if mtime is not None:
        stamp = mtime.timestamp()
        os.utime(path, (stamp, stamp))
    return path


class TestBatchTimestamp:
    def test_reads_the_stamp_from_each_filename_shape(self) -> None:
        for name in (
            "findings-shadow-batch-20260806T141238Z.jsonl",
            "summary-shadow-batch-20260806T141238Z.json",
            "report-shadow-batch-20260806T141238Z.md",
        ):
            assert batch_timestamp(name) == datetime(2026, 8, 6, 14, 12, 38, tzinfo=UTC)

    def test_tolerates_the_collision_suffix(self) -> None:
        """unique_batch_path plakt er -2 achter bij twee runs in één seconde."""
        assert batch_timestamp("report-shadow-batch-20260806T141238Z-2.md") == datetime(
            2026, 8, 6, 14, 12, 38, tzinfo=UTC
        )

    def test_returns_none_when_there_is_no_stamp(self) -> None:
        assert batch_timestamp("trend.jsonl") is None
        assert batch_timestamp("report-handmatig.md") is None

    def test_returns_none_on_an_impossible_date(self) -> None:
        assert batch_timestamp("report-shadow-batch-20261332T141238Z.md") is None


class TestPrune:
    def test_deletes_material_older_than_the_term(self, tmp_path: Path) -> None:
        old = "shadow-batch-20260601T100000Z"
        make(tmp_path / "findings", f"findings-{old}.jsonl")
        make(tmp_path / "findings", f"summary-{old}.json")
        make(tmp_path / "reports", f"report-{old}.md")

        result = prune([tmp_path / "findings", tmp_path / "reports"], 30, now=NOW)

        assert result.total == 3
        assert not list((tmp_path / "findings").iterdir())
        assert not list((tmp_path / "reports").iterdir())

    def test_keeps_material_inside_the_term(self, tmp_path: Path) -> None:
        recent = "shadow-batch-20260805T100000Z"
        make(tmp_path / "reports", f"report-{recent}.md")

        result = prune([tmp_path / "reports"], 30, now=NOW)

        assert result.total == 0
        assert (tmp_path / "reports" / f"report-{recent}.md").exists()

    def test_a_refreshed_mtime_does_not_rescue_an_old_report(self, tmp_path: Path) -> None:
        """De kern van de bug: rapport van juni, vannacht herschreven."""
        old = "shadow-batch-20260601T100000Z"
        path = make(tmp_path / "reports", f"report-{old}.md", mtime=NOW)

        prune([tmp_path / "reports"], 30, now=NOW)

        assert not path.exists()

    def test_trend_is_never_touched(self, tmp_path: Path) -> None:
        """Alleen geaggregeerde cijfers, geen snippets — valt buiten de termijn."""
        trend = make(tmp_path / "reports", "trend.jsonl")

        prune([tmp_path / "reports"], 30, now=NOW)

        assert trend.exists()

    def test_unreadable_names_are_left_alone_and_counted(self, tmp_path: Path) -> None:
        odd = make(tmp_path / "reports", "report-handmatige-analyse.md")

        result = prune([tmp_path / "reports"], 30, now=NOW)

        assert odd.exists()
        assert result.unparsed == ["report-handmatige-analyse.md"]

    def test_zero_days_means_never(self, tmp_path: Path) -> None:
        path = make(tmp_path / "reports", "report-shadow-batch-20200101T100000Z.md")

        result = prune([tmp_path / "reports"], 0, now=NOW)

        assert result.total == 0
        assert path.exists()

    def test_dry_run_reports_without_deleting(self, tmp_path: Path) -> None:
        path = make(tmp_path / "reports", "report-shadow-batch-20260601T100000Z.md")

        result = prune([tmp_path / "reports"], 30, now=NOW, dry_run=True)

        assert result.total == 1
        assert path.exists()

    def test_missing_directory_is_not_an_error(self, tmp_path: Path) -> None:
        assert prune([tmp_path / "bestaat-niet"], 30, now=NOW).total == 0


class TestPruneCli:
    def test_reports_the_spread_per_kind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        old = "shadow-batch-20200101T100000Z"
        make(tmp_path / "findings", f"findings-{old}.jsonl")
        make(tmp_path / "findings", f"summary-{old}.json")
        make(tmp_path / "reports", f"report-{old}.md")
        monkeypatch.setenv("SHADOWLAB_FINDINGS_DIR", str(tmp_path / "findings"))
        monkeypatch.setenv("SHADOWLAB_REPORT_DIR", str(tmp_path / "reports"))

        assert main(["prune", "--retention-days", "30"]) == 0

        out = capsys.readouterr().out
        assert "1 findings" in out
        assert "1 report" in out
        assert "1 summary" in out

    def test_dry_run_leaves_everything_in_place(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        path = make(tmp_path / "reports", "report-shadow-batch-20200101T100000Z.md")
        monkeypatch.setenv("SHADOWLAB_FINDINGS_DIR", str(tmp_path / "findings"))
        monkeypatch.setenv("SHADOWLAB_REPORT_DIR", str(tmp_path / "reports"))

        assert main(["prune", "--retention-days", "30", "--dry-run"]) == 0

        assert path.exists()
        assert "zou verdwijnen" in capsys.readouterr().out


def test_prune_leaves_the_gate_ijkset_and_benchmarks_alone(tmp_path) -> None:
    """De ijkset is synthetisch en permanent; hij mag nooit meeverdwijnen.

    Het bewijsmateriaal van het gate-ijkpunt bestaat er juist uit dat het
    aangroeit. Een patroon dat ooit wordt verruimd naar ``*.json`` zou hier
    stilzwijgend de hele meetreeks wissen — vandaar deze test naast de
    bestaande patronen.
    """
    from shadowlab.retention import prune

    report_dir = tmp_path / "reports"
    fixtures_dir = tmp_path / "fixtures"
    report_dir.mkdir()
    fixtures_dir.mkdir()
    oud = "2020-01-01T00:00:00+00:00"
    (report_dir / "gate-benchmark-20200101T000000Z.json").write_text(oud, encoding="utf-8")
    (report_dir / "gate-trend.jsonl").write_text("{}\n", encoding="utf-8")
    (fixtures_dir / "gate-fixtures.jsonl").write_text("{}\n", encoding="utf-8")
    # Eén echt verlopen rapport, zodat de prune aantoonbaar iets deed.
    (report_dir / "report-shadow-batch-20200101T000000Z.md").write_text("x", encoding="utf-8")

    result = prune([report_dir, fixtures_dir], 30)

    assert result.total == 1
    assert (report_dir / "gate-benchmark-20200101T000000Z.json").exists()
    assert (report_dir / "gate-trend.jsonl").exists()
    assert (fixtures_dir / "gate-fixtures.jsonl").exists()


def test_prune_leaves_the_review_ledger_alone(tmp_path) -> None:
    """Het grootboek bevat geen persoonsgegevens en is bewust permanent.

    Een verruimd patroon (``*.jsonl``) zou hier stilzwijgend de enige
    precisiemeting wissen — precies het bewijs dat een DPO nodig heeft.
    Vandaar deze test naast de bestaande patronen.
    """
    from shadowlab.retention import prune

    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    findings_dir.mkdir()
    review_dir.mkdir()
    ledger = review_dir / "verdicts.jsonl"
    ledger.write_text("{}\n", encoding="utf-8")
    stamped = review_dir / "verdicts-shadow-batch-20200101T000000Z.jsonl"
    stamped.write_text("{}\n", encoding="utf-8")
    expired = findings_dir / "findings-shadow-batch-20200101T000000Z.jsonl"
    expired.write_text("x", encoding="utf-8")

    result = prune([findings_dir, review_dir], 30)

    assert result.total == 1
    assert ledger.exists()
    assert stamped.exists()
    assert not expired.exists()
