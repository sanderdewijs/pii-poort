"""Steekproef: stratificatie per dag, grootboekrotatie, dekking en dataminimalisatie.

Aanleiding: een shadowlab-run mat geen recall, omdat de batches
alleen productiedata bevatten en dus geen canary-ground-truth. De steekproef
levert de productiehelft van een gemengde run.

Tweede aanleiding (2026-08-07): de stratificatie ging per kalendermaand, maar
SHADOW_RETENTION_DAYS=14 laat nooit meer dan één maandbucket bestaan. "8 per
maand" was daardoor "8 per nacht", terwijl er ~18 records/dag binnenkwamen —
de rest verliep ongezien. Vandaar dagbuckets én een dekkingstelling die het
meldt zodra de greep kleiner is dan de instroom.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.vault import Vault
from shadowlab.__main__ import main
from shadowlab.sample import LEDGER_FILENAME, ShadowSampler
from tests.shadowlab.test_export import read_batch, seed_shadow


def seed_day(vault: Vault, day: str, count: int, *, prefix: str = "req") -> list[str]:
    """Zet ``count`` rijen weg op ``day`` (``YYYY-MM-DD``); geeft de ids terug."""
    ids = []
    for i in range(count):
        request_id = f"{prefix}_{day}_{i:03d}"
        seed_shadow(vault, request_id, timestamp=f"{day} 10:{i // 60:02d}:{i % 60:02d}")
        ids.append(request_id)
    return ids


class TestStratification:
    def test_busy_day_does_not_dominate(self, temp_vault: Vault, tmp_path: Path) -> None:
        """Een drukke dag mag de greep niet vullen ten koste van de rest."""
        seed_day(temp_vault, "2026-08-03", 2)
        seed_day(temp_vault, "2026-08-04", 40)
        seed_day(temp_vault, "2026-08-05", 45)

        draw = ShadowSampler(
            temp_vault, tmp_path, per_day=3, source="demo-app", seed=1
        ).select()

        assert len(draw.per_day["2026-08-04"]) == 3
        assert len(draw.per_day["2026-08-05"]) == 3
        # De magere dag levert wat hij heeft, en wordt niet weggedrukt.
        assert len(draw.per_day["2026-08-03"]) == 2

    def test_capacity_scales_with_the_window_not_the_month(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """De kern van de fix: veertien dagen leveren veertien buckets, geen één.

        Per maand gestratificeerd zou dit één bucket zijn en dus ``per_day``
        records opleveren, ongeacht hoe breed het venster is.
        """
        for day in range(1, 15):
            seed_day(temp_vault, f"2026-08-{day:02d}", 18)

        draw = ShadowSampler(
            temp_vault, tmp_path, per_day=3, source="demo-app", seed=1
        ).select()

        assert len(draw.per_day) == 14
        assert draw.total == 42

    def test_lean_day_yields_all_it_has_without_error(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2026-08-01", 3)

        draw = ShadowSampler(
            temp_vault, tmp_path, per_day=25, source="demo-app", seed=1
        ).select()

        assert len(draw.per_day["2026-08-01"]) == 3

    def test_same_seed_reproduces_the_draw(self, temp_vault: Vault, tmp_path: Path) -> None:
        seed_day(temp_vault, "2026-05-04", 40)

        def draw(seed: int) -> dict:
            return ShadowSampler(
                temp_vault, tmp_path, per_day=8, source="demo-app", seed=seed
            ).select().per_day

        assert draw(7) == draw(7)
        assert draw(7) != draw(8)


class TestCoverage:
    """Wat de trekking níet dekt, moet in de uitvoer staan en niet stil verdwijnen."""

    def test_counts_window_ledger_and_backlog(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2026-08-05", 18)

        def sampler() -> ShadowSampler:
            return ShadowSampler(
                temp_vault, tmp_path, per_day=5, source="demo-app", seed=1
            )

        first = sampler().run()
        assert first.coverage.candidates == 18
        assert first.coverage.already_drawn == 0
        assert first.coverage.drawn_now == 5
        assert first.coverage.backlog == 13

        second = sampler().run()
        assert second.coverage.already_drawn == 5
        assert second.coverage.drawn_now == 5
        assert second.coverage.backlog == 8

    def test_flags_records_that_expire_before_their_turn(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """Achttien records op één dag, één per nacht, nog twee nachten te gaan."""
        seed_day(temp_vault, "2026-08-05", 18)

        result = ShadowSampler(
            temp_vault,
            tmp_path,
            per_day=1,
            source="demo-app",
            seed=1,
            retention_days=3,
            now=datetime(2026, 8, 5, 23, 0, tzinfo=UTC),
        ).run()

        # 17 over, nog 2 nachten à 1 record: 15 halen de bewaargrens niet.
        assert result.coverage.backlog == 17
        assert result.coverage.expiring_unseen == 15

    def test_enough_capacity_leaves_nothing_expiring(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """Instroom 18/dag, quotum 3, retentie 14: elke dag is op tijd leeg."""
        seed_day(temp_vault, "2026-08-05", 18)

        result = ShadowSampler(
            temp_vault,
            tmp_path,
            per_day=3,
            source="demo-app",
            seed=1,
            retention_days=14,
            now=datetime(2026, 8, 5, 23, 0, tzinfo=UTC),
        ).run()

        assert result.coverage.backlog == 15
        assert result.coverage.expiring_unseen == 0

    def test_unknown_retention_does_not_guess(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """Zonder bewaartermijn valt er niets te voorspellen; dan liever nul dan onzin."""
        seed_day(temp_vault, "2026-08-05", 18)

        result = ShadowSampler(
            temp_vault, tmp_path, per_day=1, source="demo-app", seed=1
        ).run()

        assert result.coverage.backlog == 17
        assert result.coverage.expiring_unseen == 0


class TestLedgerRotation:
    def test_second_run_draws_different_records(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """Het hele punt van het grootboek: nachtelijke runs roteren."""
        seed_day(temp_vault, "2026-04-09", 30)

        def sampler() -> ShadowSampler:
            return ShadowSampler(
                temp_vault, tmp_path, per_day=10, source="demo-app", seed=3
            )

        first = sampler().run()
        second = sampler().run()

        first_ids = {row["request_id"] for row in read_batch(first.path)}
        second_ids = {row["request_id"] for row in read_batch(second.path)}

        assert len(first_ids) == 10
        assert len(second_ids) == 10
        assert not (first_ids & second_ids)

    def test_a_day_is_drained_before_it_would_expire(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """Achttien records, drie per nacht: na zes nachten is de dag leeg.

        Zes nachten past ruim binnen veertien bewaardagen — precies de marge die
        de maandstratificatie niet had.
        """
        seed_day(temp_vault, "2026-08-05", 18)

        def sampler() -> ShadowSampler:
            return ShadowSampler(
                temp_vault, tmp_path, per_day=3, source="demo-app", seed=3
            )

        drawn: set[str] = set()
        for _ in range(6):
            result = sampler().run()
            drawn |= {row["request_id"] for row in read_batch(result.path)}

        assert len(drawn) == 18
        assert sampler().run().exhausted is True

    def test_reports_exhausted_when_everything_has_been_drawn(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2026-02-11", 4)

        def sampler() -> ShadowSampler:
            return ShadowSampler(
                temp_vault, tmp_path, per_day=10, source="demo-app", seed=3
            )

        sampler().run()
        second = sampler().run()

        assert second.exhausted is True
        assert second.path is None
        assert second.exported == 0

    def test_ledger_survives_as_readable_json(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2026-02-11", 4)
        sampler = ShadowSampler(
            temp_vault, tmp_path, per_day=2, source="demo-app", seed=3
        )

        sampler.run()

        ledger = json.loads((sampler.export_dir / LEDGER_FILENAME).read_text())
        assert len(ledger["request_ids"]) == 2


class TestFilters:
    def test_date_range_bounds_are_respected(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2025-12-31", 5)
        seed_day(temp_vault, "2026-01-05", 5)
        seed_day(temp_vault, "2026-02-02", 5)

        draw = ShadowSampler(
            temp_vault,
            tmp_path,
            per_day=10,
            since="2026-01-01",
            until="2026-02-01",
            source="demo-app",
            seed=1,
        ).select()

        assert set(draw.per_day) == {"2026-01-05"}

    def test_source_filter_excludes_other_streams(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_shadow(temp_vault, "req_prod", source="demo-app", timestamp="2026-06-01 10:00:00")
        seed_shadow(
            temp_vault, "req_canary", source="shadowlab-canary", timestamp="2026-06-01 11:00:00"
        )

        draw = ShadowSampler(
            temp_vault, tmp_path, per_day=10, source="demo-app", seed=1
        ).select()

        assert draw.per_day["2026-06-01"] == ["req_prod"]

    def test_stream_lives_in_its_own_subdirectory(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        """Mag niet botsen met de cursor-stroom van ShadowExporter."""
        sampler = ShadowSampler(temp_vault, tmp_path, source="demo-app")

        assert sampler.export_dir == tmp_path / "sample-source-demo-app"


class TestDataMinimisation:
    def test_selection_does_not_decrypt(self, temp_vault: Vault, tmp_path: Path) -> None:
        """De trekking draait op (request_id, dag); onleesbare tekst hindert niet.

        Sloopt de ciphertext van elke rij: kon ``select()`` alleen werken door te
        ontsleutelen, dan zou dit stukslaan of rijen laten verdwijnen.
        """
        seed_day(temp_vault, "2026-06-02", 6)
        with sqlite3.connect(temp_vault._config.db_path) as conn:  # noqa: SLF001
            conn.execute("UPDATE shadow_log SET encrypted_redacted_text = ?", (b"kapot",))

        draw = ShadowSampler(
            temp_vault, tmp_path, per_day=4, source="demo-app", seed=1
        ).select()

        assert len(draw.per_day["2026-06-02"]) == 4

    def test_undecryptable_rows_are_counted_and_not_redrawn(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2026-06-02", 3)
        with sqlite3.connect(temp_vault._config.db_path) as conn:  # noqa: SLF001
            conn.execute("UPDATE shadow_log SET encrypted_redacted_text = ?", (b"kapot",))

        sampler = ShadowSampler(
            temp_vault, tmp_path, per_day=3, source="demo-app", seed=1
        )
        result = sampler.run()

        assert result.undecryptable == 3
        assert result.exported == 0
        assert result.path is None
        # Wel in het grootboek: opnieuw trekken repareert niets.
        assert sampler.select().per_day == {}

    def test_no_partial_file_is_left_behind(
        self, temp_vault: Vault, tmp_path: Path
    ) -> None:
        seed_day(temp_vault, "2026-06-02", 3)
        sampler = ShadowSampler(
            temp_vault, tmp_path, per_day=2, source="demo-app", seed=1
        )

        sampler.run()

        assert list(sampler.export_dir.glob("*.part")) == []


class TestCLI:
    def test_unfiltered_sample_requires_explicit_all(
        self, temp_vault: Vault, capsys: pytest.CaptureFixture
    ) -> None:
        """Zelfde poort als export: echte casustekst nooit per ongeluk."""
        assert main(["sample"]) == 2
        assert "echte casustekst" in capsys.readouterr().err

    def test_all_and_filter_together_are_rejected(
        self, temp_vault: Vault, capsys: pytest.CaptureFixture
    ) -> None:
        assert main(["sample", "--all", "--source", "demo-app"]) == 2
        assert "niet beide" in capsys.readouterr().err

    def test_dry_run_reports_the_spread_without_writing(
        self, temp_vault: Vault, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ) -> None:
        monkeypatch.setenv("SHADOWLAB_EXPORT_DIR", str(tmp_path))
        seed_day(temp_vault, "2026-06-02", 12)
        seed_day(temp_vault, "2026-06-03", 4)

        assert main(["sample", "--source", "demo-app", "--per-day", "5", "--dry-run"]) == 0

        out = capsys.readouterr().out
        assert "2026-06-02: 5" in out
        assert "2026-06-03: 4" in out
        assert "Dekking — 16 in venster" in out
        assert not list(tmp_path.rglob("shadow-batch-*.jsonl"))

    def test_warns_when_the_draw_cannot_keep_up_with_retention(
        self, temp_vault: Vault, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ) -> None:
        """De melding die er niet was toen dit maandenlang stil misging."""
        monkeypatch.setenv("SHADOWLAB_EXPORT_DIR", str(tmp_path))
        seed_day(temp_vault, "2026-06-02", 40)

        assert main(
            [
                "sample", "--source", "demo-app",
                "--per-day", "1", "--retention-days", "2", "--dry-run",
            ]
        ) == 0

        err = capsys.readouterr().err
        assert "verlopen ongezien" in err
        assert "verhoog --per-day" in err

    def test_per_day_must_be_positive(
        self, temp_vault: Vault, capsys: pytest.CaptureFixture
    ) -> None:
        assert main(["sample", "--source", "demo-app", "--per-day", "0"]) == 2
        assert "--per-day" in capsys.readouterr().err
