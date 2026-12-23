"""Exporter: cursor-gedrag, multi-vault decryptie, corrupte rijen, atomiciteit,
filter-streams (canary-only) en CLI-guards."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.vault import Vault
from shadowlab.__main__ import main
from shadowlab.export import (
    CURSOR_FILENAME,
    ShadowExporter,
    filter_stream_slug,
    unique_batch_path,
)


def seed_shadow(
    vault: Vault,
    request_id: str,
    *,
    vault_id: str = "case_1",
    source: str = "demo-app",
    text: str = "Cliënt <PERSON_a4f2> gemeld.",
    timestamp: str | None = None,
) -> None:
    vault.log_shadow(
        request_id=request_id,
        vault_id=vault_id,
        source=source,
        span_metadata=json.dumps(
            [{"start": 8, "end": 21, "type": "PERSON", "layer": "ner", "score": 0.85}]
        ),
        redacted_text=text,
    )
    if timestamp is not None:
        # log_shadow always stamps CURRENT_TIMESTAMP; tests need distinct
        # timestamps to exercise cursor ordering deterministically.
        with sqlite3.connect(vault._config.db_path) as conn:  # noqa: SLF001
            conn.execute(
                "UPDATE shadow_log SET timestamp = ? WHERE request_id = ?",
                (timestamp, request_id),
            )


def read_batch(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class TestFetchShadowSince:
    def test_orders_by_timestamp_then_request_id(self, temp_vault: Vault) -> None:
        seed_shadow(temp_vault, "req_b", timestamp="2026-07-16 10:00:00")
        seed_shadow(temp_vault, "req_a", timestamp="2026-07-16 10:00:00")
        seed_shadow(temp_vault, "req_c", timestamp="2026-07-16 09:00:00")

        entries = temp_vault.fetch_shadow_since()
        assert [e["request_id"] for e in entries] == ["req_c", "req_a", "req_b"]

    def test_cursor_excludes_up_to_and_including(self, temp_vault: Vault) -> None:
        seed_shadow(temp_vault, "req_a", timestamp="2026-07-16 10:00:00")
        seed_shadow(temp_vault, "req_b", timestamp="2026-07-16 10:00:00")
        seed_shadow(temp_vault, "req_c", timestamp="2026-07-16 11:00:00")

        entries = temp_vault.fetch_shadow_since(
            after_timestamp="2026-07-16 10:00:00", after_request_id="req_a"
        )
        assert [e["request_id"] for e in entries] == ["req_b", "req_c"]

    def test_undecryptable_row_kept_with_none_text(self, temp_vault: Vault) -> None:
        seed_shadow(temp_vault, "req_ok")
        with sqlite3.connect(temp_vault._config.db_path) as conn:  # noqa: SLF001
            conn.execute(
                """
                INSERT INTO shadow_log
                    (request_id, vault_id, source, span_metadata, encrypted_redacted_text)
                VALUES ('req_bad', 'case_1', 'demo-app', '[]', X'DEADBEEF')
                """
            )

        entries = temp_vault.fetch_shadow_since()
        by_id = {e["request_id"]: e for e in entries}
        assert by_id["req_ok"]["redacted_text"] == "Cliënt <PERSON_a4f2> gemeld."
        assert by_id["req_bad"]["redacted_text"] is None

    def test_vault_id_filter_sql(
        self, temp_vault: Vault
    ) -> None:
        seed_shadow(temp_vault, "req_real", vault_id="case_1", timestamp="2026-07-16 10:00:00")
        seed_shadow(
            temp_vault, "req_canary", vault_id="shadowlab", timestamp="2026-07-16 11:00:00"
        )
        entries = temp_vault.fetch_shadow_since(vault_id="shadowlab")
        assert [e["request_id"] for e in entries] == ["req_canary"]

    def test_source_and_cursor_compose(self, temp_vault: Vault) -> None:
        seed_shadow(
            temp_vault,
            "req_a",
            source="shadowlab-canary",
            timestamp="2026-07-16 10:00:00",
        )
        seed_shadow(
            temp_vault,
            "req_b",
            source="shadowlab-canary",
            timestamp="2026-07-16 11:00:00",
        )
        seed_shadow(
            temp_vault,
            "req_other",
            source="demo-app",
            timestamp="2026-07-16 12:00:00",
        )
        entries = temp_vault.fetch_shadow_since(
            after_timestamp="2026-07-16 10:00:00",
            after_request_id="req_a",
            source="shadowlab-canary",
        )
        assert [e["request_id"] for e in entries] == ["req_b"]


class TestFilterStreamSlug:
    def test_slug_schemes(self) -> None:
        assert filter_stream_slug() is None
        assert filter_stream_slug(vault_id="shadowlab") == "vault-shadowlab"
        assert filter_stream_slug(source="shadowlab-canary") == "source-shadowlab-canary"
        assert (
            filter_stream_slug(vault_id="shadowlab", source="shadowlab-canary")
            == "vault-shadowlab_source-shadowlab-canary"
        )
        assert filter_stream_slug(vault_id="Case/1!") == "vault-case-1"


class TestExporter:
    @pytest.fixture
    def export_dir(self, tmp_path: Path) -> Path:
        return tmp_path / "export"

    def test_first_run_exports_all_and_writes_cursor(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        for i in range(3):
            seed_shadow(temp_vault, f"req_{i}", timestamp=f"2026-07-16 10:0{i}:00")

        result = ShadowExporter(temp_vault, export_dir).run()

        assert result.exported == 3 and result.undecryptable == 0
        batch = read_batch(result.path)
        assert [e["request_id"] for e in batch] == ["req_0", "req_1", "req_2"]
        assert batch[0]["redacted_text"] == "Cliënt <PERSON_a4f2> gemeld."
        assert batch[0]["spans"][0]["layer"] == "ner", "span_metadata must be parsed JSON"

        cursor = json.loads((export_dir / CURSOR_FILENAME).read_text())
        assert cursor == {"timestamp": "2026-07-16 10:02:00", "request_id": "req_2"}

    def test_second_run_without_new_entries_writes_nothing(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        seed_shadow(temp_vault, "req_0", timestamp="2026-07-16 10:00:00")
        exporter = ShadowExporter(temp_vault, export_dir)
        first = exporter.run()

        second = exporter.run()
        assert second.exported == 0 and second.path is None
        batches = list(export_dir.glob("shadow-batch-*.jsonl"))
        assert batches == [first.path]

    def test_incremental_run_exports_only_new(self, temp_vault: Vault, export_dir: Path) -> None:
        seed_shadow(temp_vault, "req_0", timestamp="2026-07-16 10:00:00")
        exporter = ShadowExporter(temp_vault, export_dir)
        exporter.run()

        seed_shadow(temp_vault, "req_1", timestamp="2026-07-16 11:00:00")
        seed_shadow(temp_vault, "req_2", timestamp="2026-07-16 12:00:00")
        result = exporter.run()

        assert result.exported == 2
        assert [e["request_id"] for e in read_batch(result.path)] == ["req_1", "req_2"]

    def test_multiple_vaults_each_decrypt(self, temp_vault: Vault, export_dir: Path) -> None:
        seed_shadow(temp_vault, "req_a", vault_id="case_1", text="tekst A")
        seed_shadow(temp_vault, "req_b", vault_id="case_2", text="tekst B")

        result = ShadowExporter(temp_vault, export_dir).run()
        by_id = {e["request_id"]: e for e in read_batch(result.path)}
        assert by_id["req_a"]["redacted_text"] == "tekst A"
        assert by_id["req_b"]["redacted_text"] == "tekst B"

    def test_cursor_advances_past_undecryptable_rows(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        seed_shadow(temp_vault, "req_ok", timestamp="2026-07-16 10:00:00")
        with sqlite3.connect(temp_vault._config.db_path) as conn:  # noqa: SLF001
            conn.execute(
                """
                INSERT INTO shadow_log
                    (request_id, vault_id, source, timestamp, span_metadata,
                     encrypted_redacted_text)
                VALUES ('req_bad', 'case_1', 'demo-app', '2026-07-16 11:00:00',
                        '[]', X'DEADBEEF')
                """
            )

        exporter = ShadowExporter(temp_vault, export_dir)
        result = exporter.run()
        assert result.exported == 1 and result.undecryptable == 1

        cursor = json.loads((export_dir / CURSOR_FILENAME).read_text())
        assert cursor["request_id"] == "req_bad", "cursor must not re-read the corrupt row"
        assert exporter.run().undecryptable == 0

    def test_pagination_spans_pages(self, temp_vault: Vault, export_dir: Path) -> None:
        for i in range(7):
            seed_shadow(temp_vault, f"req_{i}", timestamp=f"2026-07-16 10:00:0{i}")

        result = ShadowExporter(temp_vault, export_dir, page_size=3).run()
        assert result.exported == 7
        assert [e["request_id"] for e in read_batch(result.path)] == [
            f"req_{i}" for i in range(7)
        ]

    def test_no_part_files_left_behind(self, temp_vault: Vault, export_dir: Path) -> None:
        seed_shadow(temp_vault, "req_0")
        exporter = ShadowExporter(temp_vault, export_dir)
        exporter.run()
        exporter.run()  # lege run: .part moet ook dan opgeruimd zijn
        assert not list(export_dir.glob("*.part"))

    def test_filter_excludes_non_matching_rows(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        seed_shadow(
            temp_vault,
            "req_real",
            vault_id="case_1",
            text="echte tekst",
            timestamp="2026-07-16 10:00:00",
        )
        seed_shadow(
            temp_vault,
            "req_canary_1",
            vault_id="shadowlab",
            text="canary A",
            timestamp="2026-07-16 11:00:00",
        )
        seed_shadow(
            temp_vault,
            "req_canary_2",
            vault_id="shadowlab",
            text="canary B",
            timestamp="2026-07-16 12:00:00",
        )

        result = ShadowExporter(temp_vault, export_dir, vault_id="shadowlab").run()

        assert result.exported == 2
        assert [e["request_id"] for e in read_batch(result.path)] == [
            "req_canary_1",
            "req_canary_2",
        ]
        stream_dir = export_dir / "vault-shadowlab"
        assert result.path is not None
        assert result.path.parent == stream_dir
        assert (stream_dir / CURSOR_FILENAME).exists()
        assert not (export_dir / CURSOR_FILENAME).exists()

    def test_filter_and_unfiltered_streams_do_not_share_cursor(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        """KEY: per-stream cursors — filtered export must not starve --all."""
        seed_shadow(
            temp_vault,
            "req_real",
            vault_id="case_1",
            text="echte casustekst",
            timestamp="2026-07-16 09:00:00",
        )
        seed_shadow(
            temp_vault,
            "req_canary",
            vault_id="shadowlab",
            text="canary tekst",
            timestamp="2026-07-16 10:00:00",
        )

        filtered = ShadowExporter(temp_vault, export_dir, vault_id="shadowlab").run()
        assert filtered.exported == 1
        assert [e["request_id"] for e in read_batch(filtered.path)] == ["req_canary"]

        unfiltered = ShadowExporter(temp_vault, export_dir).run()
        assert unfiltered.exported == 2
        ids = [e["request_id"] for e in read_batch(unfiltered.path)]
        assert "req_real" in ids, "real rows predating filtered cursor must still export"
        assert "req_canary" in ids
        assert (export_dir / CURSOR_FILENAME).exists()
        assert (export_dir / "vault-shadowlab" / CURSOR_FILENAME).exists()

    def test_undecryptable_inside_filter_advances_cursor(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        seed_shadow(
            temp_vault,
            "req_ok",
            vault_id="shadowlab",
            timestamp="2026-07-16 10:00:00",
        )
        with sqlite3.connect(temp_vault._config.db_path) as conn:  # noqa: SLF001
            conn.execute(
                """
                INSERT INTO shadow_log
                    (request_id, vault_id, source, timestamp, span_metadata,
                     encrypted_redacted_text)
                VALUES ('req_bad', 'shadowlab', 'shadowlab-canary',
                        '2026-07-16 11:00:00', '[]', X'DEADBEEF')
                """
            )
        # Non-matching vault must not be decrypted / counted on this stream.
        seed_shadow(
            temp_vault,
            "req_other",
            vault_id="case_1",
            timestamp="2026-07-16 12:00:00",
        )

        exporter = ShadowExporter(temp_vault, export_dir, vault_id="shadowlab")
        result = exporter.run()
        assert result.exported == 1 and result.undecryptable == 1

        cursor = json.loads(
            (export_dir / "vault-shadowlab" / CURSOR_FILENAME).read_text()
        )
        assert cursor["request_id"] == "req_bad"
        assert exporter.run().undecryptable == 0

    def test_no_matches_cleans_part_and_writes_no_batch(
        self, temp_vault: Vault, export_dir: Path
    ) -> None:
        seed_shadow(temp_vault, "req_real", vault_id="case_1", timestamp="2026-07-16 10:00:00")

        result = ShadowExporter(temp_vault, export_dir, vault_id="shadowlab").run()

        assert result.exported == 0 and result.path is None
        stream_dir = export_dir / "vault-shadowlab"
        assert stream_dir.is_dir()
        assert not list(stream_dir.glob("shadow-batch-*.jsonl"))
        assert not list(stream_dir.glob("*.part"))
        assert not list(export_dir.glob("*.part"))


class TestUniqueBatchPath:
    """Twee runs binnen dezelfde seconde mogen elkaars batch niet wissen.

    De batchnaam draagt secondeprecisie; zonder deze bescherming hernoemt de
    tweede run zijn ``.part`` over de batch van de eerste heen en is die stil
    verdwenen. Gevonden op 2026-08-07 doordat twee steekproefruns in één test
    hetzelfde bestand opleverden.
    """

    def test_returns_plain_name_when_free(self, tmp_path: Path) -> None:
        moment = datetime(2026, 8, 7, 9, 30, 0, tzinfo=UTC)

        path = unique_batch_path(tmp_path, moment)

        assert path.name == "shadow-batch-20260807T093000Z.jsonl"

    def test_sidesteps_an_existing_batch(self, tmp_path: Path) -> None:
        moment = datetime(2026, 8, 7, 9, 30, 0, tzinfo=UTC)
        (tmp_path / "shadow-batch-20260807T093000Z.jsonl").write_text("bestaand")

        path = unique_batch_path(tmp_path, moment)

        assert path.name == "shadow-batch-20260807T093000Z-2.jsonl"
        assert (tmp_path / "shadow-batch-20260807T093000Z.jsonl").read_text() == "bestaand"

    def test_keeps_counting_past_the_second_collision(self, tmp_path: Path) -> None:
        moment = datetime(2026, 8, 7, 9, 30, 0, tzinfo=UTC)
        for name in (
            "shadow-batch-20260807T093000Z.jsonl",
            "shadow-batch-20260807T093000Z-2.jsonl",
        ):
            (tmp_path / name).write_text("bestaand")

        assert unique_batch_path(tmp_path, moment).name == "shadow-batch-20260807T093000Z-3.jsonl"

    def test_result_still_matches_the_inbox_glob(self, tmp_path: Path) -> None:
        """De analyse zoekt op shadow-batch-*.jsonl; het achtervoegsel mag dat niet breken."""
        moment = datetime(2026, 8, 7, 9, 30, 0, tzinfo=UTC)
        (tmp_path / "shadow-batch-20260807T093000Z.jsonl").write_text("bestaand")

        path = unique_batch_path(tmp_path, moment)
        path.write_text("nieuw")

        assert path in list(tmp_path.glob("shadow-batch-*.jsonl"))


class TestExportCli:
    def test_export_without_filter_or_all_exits_2(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["export"]) == 2
        err = capsys.readouterr().err
        assert "ongefilterde export bevat echte casustekst" in err
        assert "--all" in err

    def test_export_all_plus_filter_exits_2(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["export", "--all", "--vault-id", "shadowlab"]) == 2
        err = capsys.readouterr().err
        assert "--all" in err
