"""Analyze pipeline: token masking, redactor-miss/partial/clean, layer A."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.pseudonymizer import TOKEN_PATTERN, mask_tokens
from shadowlab.analyze.layer_presidio import snippet
from shadowlab.analyze.pipeline import (
    AVAILABLE_LAYERS,
    analyze_batch,
    classify_stream,
    discover_batch_paths,
    find_leaked_fragments,
    find_occurrences,
    load_manifest_index,
    resolve_layers,
    significant_fragments,
    spans_overlap,
)

VALID_BSN = "111222333"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _batch_record(
    request_id: str,
    redacted_text: str,
    *,
    spans: list | None = None,
    timestamp: str | None = "2026-07-16 10:00:00",
    source: str | None = "demo-app",
) -> dict:
    record = {
        "request_id": request_id,
        "vault_id": "shadowlab-test",
        "spans": spans or [],
        "redacted_text": redacted_text,
    }
    # ``None`` bootst een batch van vóór de bronkolom na.
    if source is not None:
        record["source"] = source
    # ``None`` bootst een batch van vóór de verwerkingstijd-kolom na.
    if timestamp is not None:
        record["timestamp"] = timestamp
    return record


def _manifest_entry(
    request_id: str,
    *,
    surface: str,
    pii_type: str = "NL_BSN",
    difficulty: str = "plain",
) -> dict:
    return {
        "manifest_version": 1,
        "request_id": request_id,
        "vault_id": "shadowlab-test",
        "source": "demo-app",
        "timestamp": "2026-07-16T10:00:00+00:00",
        "template_id": "test_template",
        "difficulty": difficulty,
        "injections": [
            {
                "type": pii_type,
                "canonical": surface,
                "surface": surface,
                "start": 0,
            }
        ],
    }


class TestMaskTokens:
    def test_preserves_length_and_offsets(self) -> None:
        text = "Cliënt <PERSON_a4f2> met BSN <NL_BSN_9c1e> gemeld."
        masked = mask_tokens(text)
        assert len(masked) == len(text)
        # tokens become hashes; surrounding text and positions unchanged
        assert masked.startswith("Cliënt ")
        assert masked.endswith(" gemeld.")
        person_start = text.index("<PERSON_a4f2>")
        assert masked[person_start : person_start + len("<PERSON_a4f2>")] == "#" * len(
            "<PERSON_a4f2>"
        )
        bsn_token = "<NL_BSN_9c1e>"
        bsn_start = text.index(bsn_token)
        assert masked[bsn_start : bsn_start + len(bsn_token)] == "#" * len(bsn_token)
        # non-token BSN digits (if any) would keep position — free text stays
        assert "Cliënt" in masked and "gemeld" in masked

    def test_leaves_non_token_angle_brackets(self) -> None:
        text = "zie <not_a_token> en <PERSON_zzzz> en <PERSON_a4f2>"
        masked = mask_tokens(text)
        assert "<not_a_token>" in masked
        assert "<PERSON_zzzz>" in masked  # zzzz is not hex
        assert "#" * len("<PERSON_a4f2>") in masked


class TestResolveLayers:
    def test_default_is_presidio(self) -> None:
        layers = resolve_layers(None)
        assert [name for name, _ in layers] == ["presidio"]
        assert "presidio" in AVAILABLE_LAYERS
        assert "gliner" in AVAILABLE_LAYERS

    def test_unknown_layer_lists_available(self) -> None:
        with pytest.raises(ValueError, match="niet beschikbaar") as exc:
            resolve_layers(["does_not_exist"])
        msg = str(exc.value)
        assert "presidio" in msg
        assert "gliner" in msg


class TestCanaryMatching:
    def test_redactor_miss_and_properly_redacted(
        self, tmp_path: Path
    ) -> None:
        # req_miss: BSN still present in redacted text
        # req_ok: BSN replaced by token — clean
        batch_path = tmp_path / "shadow-batch-test.jsonl"
        _write_jsonl(
            batch_path,
            [
                _batch_record(
                    "req_miss",
                    f"Notitie: BSN {VALID_BSN} niet geredigeerd.",
                ),
                _batch_record(
                    "req_ok",
                    "Notitie: BSN <NL_BSN_9c1e> wél geredigeerd.",
                ),
            ],
        )
        manifest_path = tmp_path / "canary-manifest-test.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry("req_miss", surface=VALID_BSN, difficulty="plain"),
                _manifest_entry("req_ok", surface=VALID_BSN, difficulty="embedded"),
            ],
        )
        findings_dir = tmp_path / "findings"
        layers = resolve_layers(["presidio"])
        index = load_manifest_index([manifest_path])
        summary = analyze_batch(batch_path, findings_dir, index, layers)

        assert summary["entries"] == 2
        assert summary["injections_seen"] == 2
        assert summary["redactor_misses"]["total"] == 1
        assert summary["redactor_misses"]["by_type"]["NL_BSN"] == 1
        assert summary["redactor_misses"]["by_difficulty"]["plain"] == 1
        assert "embedded" not in summary["redactor_misses"]["by_difficulty"]
        assert summary["injection_counts"]["missed"] == 1
        assert summary["injection_counts"]["clean"] == 1
        assert summary["injection_counts"]["partial"] == 0
        # surface/redactor-recall = 1 - 1/2; strict = 1 clean / 2
        assert summary["surface_recall"] == pytest.approx(0.5)
        assert summary["redactor_recall"] == pytest.approx(0.5)
        assert summary["strict_recall"] == pytest.approx(0.5)

        findings = [
            json.loads(line)
            for line in (findings_dir / "findings-shadow-batch-test.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        misses = [f for f in findings if f.get("kind") == "redactor_miss"]
        assert len(misses) == 1
        assert misses[0]["request_id"] == "req_miss"
        assert misses[0]["surface"] == VALID_BSN
        assert misses[0]["difficulty"] == "plain"

    def test_fully_redacted_injection_is_clean(self, tmp_path: Path) -> None:
        surface = "Anna Bruggenwirth-Veenhuizen"
        batch_path = tmp_path / "shadow-batch-clean.jsonl"
        _write_jsonl(
            batch_path,
            [
                _batch_record(
                    "req_clean",
                    "Naam <PERSON_09192e> volledig weggehaald uit notitie.",
                )
            ],
        )
        manifest_path = tmp_path / "canary-manifest-clean.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_clean",
                    surface=surface,
                    pii_type="PERSON",
                    difficulty="plain",
                )
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["injection_counts"]["clean"] == 1
        assert summary["injection_counts"]["partial"] == 0
        assert summary["injection_counts"]["missed"] == 0
        assert summary["strict_recall"] == pytest.approx(1.0)
        assert summary["surface_recall"] == pytest.approx(1.0)
        findings = [
            json.loads(line)
            for line in (
                tmp_path / "findings" / "findings-shadow-batch-clean.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        assert not any(
            f.get("kind") in {"redactor_miss", "redactor_partial"}
            for f in findings
        )

    def test_partial_surname_remains(self, tmp_path: Path) -> None:
        surface = "Anna Bruggenwirth-Veenhuizen"
        redacted = (
            "Cliënt <PERSON_09192e>Bruggenwirth-Veenhuizen kwam op consult."
        )
        batch_path = tmp_path / "shadow-batch-partial-name.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_part", redacted)])
        manifest_path = tmp_path / "canary-manifest-partial-name.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_part",
                    surface=surface,
                    pii_type="PERSON",
                    difficulty="plain",
                )
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["injection_counts"]["partial"] == 1
        assert summary["injection_counts"]["missed"] == 0
        assert summary["injection_counts"]["clean"] == 0
        # Surface gone → substring-recall 100%; strict 0%.
        assert summary["surface_recall"] == pytest.approx(1.0)
        assert summary["strict_recall"] == pytest.approx(0.0)

        findings = [
            json.loads(line)
            for line in (
                tmp_path
                / "findings"
                / "findings-shadow-batch-partial-name.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        partials = [f for f in findings if f.get("kind") == "redactor_partial"]
        assert len(partials) == 1
        leaked = {h["fragment"].casefold() for h in partials[0]["leaked_fragments"]}
        assert "bruggenwirth" in leaked
        assert "veenhuizen" in leaked
        # First name was tokenized away.
        assert "anna" not in leaked

    def test_partial_address_postcode_only(self, tmp_path: Path) -> None:
        surface = "Klaproosdreef 186, 5803 CS Alkmaar"
        redacted = (
            "Adres: Klaproosdreef 186, <NL_POSTCODE_ab12> Alkmaar in dossier."
        )
        batch_path = tmp_path / "shadow-batch-partial-addr.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_addr", redacted)])
        manifest_path = tmp_path / "canary-manifest-partial-addr.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_addr",
                    surface=surface,
                    pii_type="ADDRESS",
                    difficulty="embedded",
                )
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["injection_counts"]["partial"] == 1
        assert summary["injection_counts"]["by_type"]["ADDRESS"]["partial"] == 1
        assert summary["surface_recall"] == pytest.approx(1.0)
        assert summary["strict_recall"] == pytest.approx(0.0)

        findings = [
            json.loads(line)
            for line in (
                tmp_path
                / "findings"
                / "findings-shadow-batch-partial-addr.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        partials = [f for f in findings if f.get("kind") == "redactor_partial"]
        assert len(partials) == 1
        leaked = {h["fragment"].casefold() for h in partials[0]["leaked_fragments"]}
        assert "klaproosdreef" in leaked
        assert "alkmaar" in leaked
        # Postcode digits were tokenized.
        assert "5803" not in leaked

    def test_full_surface_present_is_missed(self, tmp_path: Path) -> None:
        surface = "Anna Bruggenwirth-Veenhuizen"
        redacted = f"Naam {surface} staat nog in de clear."
        batch_path = tmp_path / "shadow-batch-full-miss.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_full", redacted)])
        manifest_path = tmp_path / "canary-manifest-full-miss.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_full",
                    surface=surface,
                    pii_type="PERSON",
                )
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["redactor_misses"]["total"] == 1
        assert summary["injection_counts"]["missed"] == 1
        assert summary["injection_counts"]["partial"] == 0
        assert summary["surface_recall"] == pytest.approx(0.0)
        assert summary["strict_recall"] == pytest.approx(0.0)
        findings = [
            json.loads(line)
            for line in (
                tmp_path / "findings" / "findings-shadow-batch-full-miss.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        assert any(f.get("kind") == "redactor_miss" for f in findings)
        assert not any(f.get("kind") == "redactor_partial" for f in findings)

    def test_tussenvoegsel_van_alone_still_clean(self, tmp_path: Path) -> None:
        """Stopword/tussenvoegsel 'van' must not create a partial leak."""
        # Surface has only short/stopword alnum runs when first+last are gone.
        # After full tokenisation of the name, leftover plain "van" is fine.
        surface = "Jan van Dam"
        # "Jan" and "Dam" gone; only "van" remains — stopword + length < 4.
        redacted = "Naam <PERSON_abcd> van <PERSON_ef01> in notitie."
        batch_path = tmp_path / "shadow-batch-van.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_van", redacted)])
        manifest_path = tmp_path / "canary-manifest-van.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_van", surface=surface, pii_type="PERSON"
                )
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["injection_counts"]["clean"] == 1
        assert summary["injection_counts"]["partial"] == 0
        assert summary["strict_recall"] == pytest.approx(1.0)

    def test_fragment_inside_longer_word_not_counted(
        self, tmp_path: Path
    ) -> None:
        surface = "Kerk Alkmaar"
        # "Alkmaar" only as prefix of "Alkmaarse" → not a whole-word leak.
        redacted = "De Alkmaarse huisarts zag de cliënt."
        batch_path = tmp_path / "shadow-batch-boundary.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_bnd", redacted)])
        manifest_path = tmp_path / "canary-manifest-boundary.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_bnd", surface=surface, pii_type="LOCATION"
                )
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["injection_counts"]["clean"] == 1
        assert summary["injection_counts"]["partial"] == 0

    def test_layer_a_flags_unredacted_bsn(self, tmp_path: Path) -> None:
        batch_path = tmp_path / "shadow-batch-bsn.jsonl"
        text = f"Cliënt met BSN {VALID_BSN} in dossier."
        _write_jsonl(batch_path, [_batch_record("req_bsn", text)])
        findings_dir = tmp_path / "findings"
        layers = resolve_layers(["presidio"])
        summary = analyze_batch(batch_path, findings_dir, {}, layers)

        findings = [
            json.loads(line)
            for line in (findings_dir / "findings-shadow-batch-bsn.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        layer_hits = [
            f
            for f in findings
            if f.get("layer") == "presidio" and f.get("type") == "NL_BSN"
        ]
        assert layer_hits, "Presidio layer must flag valid BSN 111222333"
        hit = layer_hits[0]
        assert text[hit["start"] : hit["end"]] == VALID_BSN
        assert VALID_BSN in hit["snippet"]
        assert hit["canary"] is False
        assert summary["residual_count"] >= 1
        assert summary["redactor_recall"] is None  # no injections
        assert summary["strict_recall"] is None
        assert summary["analysis_recall"] is None

    def test_layer_catch_on_redactor_miss(self, tmp_path: Path) -> None:
        batch_path = tmp_path / "shadow-batch-catch.jsonl"
        text = f"BSN {VALID_BSN} lekte door."
        _write_jsonl(batch_path, [_batch_record("req_catch", text)])
        manifest_path = tmp_path / "canary-manifest-catch.jsonl"
        _write_jsonl(
            manifest_path,
            [_manifest_entry("req_catch", surface=VALID_BSN, difficulty="plain")],
        )
        findings_dir = tmp_path / "findings"
        summary = analyze_batch(
            batch_path,
            findings_dir,
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )

        assert summary["redactor_misses"]["total"] == 1
        assert summary["layer_catches"]["total"] == 1
        assert summary["layer_catches"]["missed"] == 1
        assert summary["layer_catches"]["partial"] == 0
        assert summary["layer_catches"]["by_layer"]["presidio"] == 1
        assert summary["analysis_recall"] == pytest.approx(1.0)
        assert summary["redactor_recall"] == pytest.approx(0.0)

        findings = [
            json.loads(line)
            for line in (findings_dir / "findings-shadow-batch-catch.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        canary_findings = [
            f
            for f in findings
            if f.get("layer") == "presidio" and f.get("canary") is True
        ]
        assert canary_findings
        assert canary_findings[0]["canary_type"] == "NL_BSN"
        assert canary_findings[0]["difficulty"] == "plain"
        # canary-tagged findings are not residuals
        assert summary["residual_count"] == sum(
            1
            for f in findings
            if f.get("kind") not in {"redactor_miss", "redactor_partial"}
            and not f.get("canary")
        )

    def test_layer_catch_on_partial_leak(self, tmp_path: Path) -> None:
        """Layer finding overlapping a leaked fragment counts as partial-catch."""
        surface = "Anna Bruggenwirth"
        # Surname left in clear; full surface gone.
        redacted = "Naam <PERSON_x> Bruggenwirth in dossier."
        batch_path = tmp_path / "shadow-batch-partial-catch.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_pc", redacted)])
        manifest_path = tmp_path / "canary-manifest-partial-catch.jsonl"
        _write_jsonl(
            manifest_path,
            [
                _manifest_entry(
                    "req_pc", surface=surface, pii_type="PERSON"
                )
            ],
        )

        # Stub layer that flags the surname span.
        surname = "Bruggenwirth"
        start = redacted.index(surname)
        end = start + len(surname)

        def stub_layer(text: str, record: dict) -> list[dict]:
            return [
                {
                    "layer": "stub",
                    "type": "PERSON",
                    "start": start,
                    "end": end,
                    "score": 0.9,
                    "snippet": surname,
                    "request_id": record.get("request_id"),
                }
            ]

        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            [("stub", stub_layer)],
        )
        assert summary["injection_counts"]["partial"] == 1
        assert summary["layer_catches"]["total"] == 1
        assert summary["layer_catches"]["partial"] == 1
        assert summary["layer_catches"]["missed"] == 0
        assert summary["layer_catches"]["by_layer"]["stub"] == 1
        # analysis-recall = 1 catch / 1 leak (partial)
        assert summary["analysis_recall"] == pytest.approx(1.0)
        assert summary["strict_recall"] == pytest.approx(0.0)
        assert summary["surface_recall"] == pytest.approx(1.0)

        findings = [
            json.loads(line)
            for line in (
                tmp_path
                / "findings"
                / "findings-shadow-batch-partial-catch.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        partials = [f for f in findings if f.get("kind") == "redactor_partial"]
        assert partials and partials[0]["caught"] is True
        assert "stub" in partials[0]["caught_by"]
        layer_hits = [f for f in findings if f.get("layer") == "stub"]
        assert layer_hits and layer_hits[0].get("canary") is True

    def test_token_masking_does_not_shift_bsn_offset(self, tmp_path: Path) -> None:
        """A token before a leaked BSN must not move the BSN's char range."""
        token = "<PERSON_a4f2>"
        # len(token) chars of filler keep the BSN at the same index
        text = f"Naam {token} BSN {VALID_BSN}."
        bsn_start = text.index(VALID_BSN)
        batch_path = tmp_path / "shadow-batch-offset.jsonl"
        _write_jsonl(batch_path, [_batch_record("req_off", text)])
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            {},
            resolve_layers(["presidio"]),
        )
        assert summary["entries"] == 1
        findings = [
            json.loads(line)
            for line in (
                tmp_path / "findings" / "findings-shadow-batch-offset.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        bsn_hits = [f for f in findings if f.get("type") == "NL_BSN"]
        assert bsn_hits
        assert bsn_hits[0]["start"] == bsn_start
        assert bsn_hits[0]["end"] == bsn_start + len(VALID_BSN)


class TestHelpers:
    def test_find_occurrences(self) -> None:
        assert find_occurrences("aa-aa-aa", "aa") == [(0, 2), (3, 5), (6, 8)]
        assert find_occurrences("hello", "x") == []
        assert find_occurrences("hello", "") == []

    def test_spans_overlap(self) -> None:
        assert spans_overlap(0, 5, 4, 10)
        assert not spans_overlap(0, 5, 5, 10)
        assert spans_overlap(2, 4, 0, 10)

    def test_significant_fragments_filters_stopwords_and_short(self) -> None:
        frags = significant_fragments("Jan van der Bruggenwirth-Veenhuizen")
        lowered = {f.casefold() for f in frags}
        assert "bruggenwirth" in lowered
        assert "veenhuizen" in lowered
        assert "van" not in lowered
        assert "der" not in lowered
        assert "jan" not in lowered  # length 3 < 4

    def test_find_leaked_fragments_word_boundary(self) -> None:
        leaked = find_leaked_fragments("Alkmaar", "De Alkmaarse regio")
        assert leaked == []
        leaked = find_leaked_fragments("Alkmaar", "Woonachtig te Alkmaar.")
        assert len(leaked) == 1
        assert leaked[0]["fragment"].casefold() == "alkmaar"


class TestDiscoverBatchPaths:
    """Batch discovery must follow the per-stream subdirectories rsync mirrors."""

    def test_finds_batches_in_stream_subdirectories(self, tmp_path: Path) -> None:
        inbox = tmp_path / "inbox"
        canary = inbox / "vault-shadowlab" / "shadow-batch-20260801T185159Z.jsonl"
        production = inbox / "source-demo-app" / "shadow-batch-20260802T020000Z.jsonl"
        loose = inbox / "shadow-batch-20260803T020000Z.jsonl"
        for path in (canary, production, loose):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

        assert discover_batch_paths(None, inbox) == sorted([canary, production, loose])

    def test_ignores_non_batch_files(self, tmp_path: Path) -> None:
        inbox = tmp_path / "inbox"
        (inbox / "source-demo-app").mkdir(parents=True)
        (inbox / "canary-manifest-20260801.jsonl").write_text("", encoding="utf-8")
        (inbox / "source-demo-app" / "cursor.json").write_text("{}", encoding="utf-8")
        partial = inbox / "source-demo-app" / "shadow-batch-20260802T020000Z.jsonl.part"
        partial.write_text("", encoding="utf-8")

        assert discover_batch_paths(None, inbox) == []

    def test_explicit_batches_win_and_missing_raises(self, tmp_path: Path) -> None:
        given = tmp_path / "elders.jsonl"
        given.write_text("", encoding="utf-8")
        assert discover_batch_paths([given], tmp_path / "leeg") == [given]

        with pytest.raises(FileNotFoundError):
            discover_batch_paths([tmp_path / "weg.jsonl"], tmp_path)

    def test_missing_inbox_is_empty(self, tmp_path: Path) -> None:
        assert discover_batch_paths(None, tmp_path / "bestaat-niet") == []


class TestRecordTimestamp:
    """Verwerkingstijd van het record reist mee tot in de findings.

    Waarom dit getest wordt: op 2026-08-09 leek een gelekt straatadres een
    gat in de nieuwe ADDRESS-recognizer, tot bleek dat het record een dag
    vóór de uitrol was verwerkt. Zonder deze kolom kost die vaststelling
    een SSH-sessie naar de vault op de VPS.
    """

    def _run(self, tmp_path: Path, records: list[dict]) -> tuple[dict, list[dict]]:
        batch_path = tmp_path / "shadow-batch-test.jsonl"
        _write_jsonl(batch_path, records)
        findings_dir = tmp_path / "findings"
        summary = analyze_batch(
            batch_path, findings_dir, {}, resolve_layers(["presidio"])
        )
        findings = [
            json.loads(line)
            for line in (findings_dir / "findings-shadow-batch-test.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        return summary, findings

    def test_residual_findings_carry_the_record_timestamp(
        self, tmp_path: Path
    ) -> None:
        summary, findings = self._run(
            tmp_path,
            [
                _batch_record(
                    "req_oud",
                    "Woont Dorpsstraat 12 en belt vaak.",
                    timestamp="2026-08-07 16:36:45",
                )
            ],
        )

        assert summary["residual_count"] >= 1
        assert findings, "presidio zou hier een adres moeten vinden"
        assert all(f["record_timestamp"] == "2026-08-07 16:36:45" for f in findings)

    def test_canary_findings_carry_it_too(self, tmp_path: Path) -> None:
        batch_path = tmp_path / "shadow-batch-test.jsonl"
        _write_jsonl(
            batch_path,
            [
                _batch_record(
                    "req_miss",
                    f"Notitie: BSN {VALID_BSN} niet geredigeerd.",
                    timestamp="2026-08-08 09:44:54",
                )
            ],
        )
        manifest_path = tmp_path / "canary-manifest-test.jsonl"
        _write_jsonl(manifest_path, [_manifest_entry("req_miss", surface=VALID_BSN)])
        findings_dir = tmp_path / "findings"
        analyze_batch(
            batch_path,
            findings_dir,
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        findings = [
            json.loads(line)
            for line in (findings_dir / "findings-shadow-batch-test.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]

        misses = [f for f in findings if f.get("kind") == "redactor_miss"]
        assert misses
        assert misses[0]["record_timestamp"] == "2026-08-08 09:44:54"

    def test_window_spans_the_oldest_and_newest_record(self, tmp_path: Path) -> None:
        summary, _ = self._run(
            tmp_path,
            [
                _batch_record("req_b", "Tekst.", timestamp="2026-08-06 16:11:05"),
                _batch_record("req_a", "Tekst.", timestamp="2026-08-04 11:55:15"),
                _batch_record("req_c", "Tekst.", timestamp="2026-08-08 09:44:54"),
            ],
        )

        assert summary["record_window"] == {
            "first": "2026-08-04 11:55:15",
            "last": "2026-08-08 09:44:54",
        }

    def test_batch_without_timestamps_yields_an_empty_window(
        self, tmp_path: Path
    ) -> None:
        """Batches van vóór deze kolom mogen de analyse niet laten vallen."""
        summary, findings = self._run(
            tmp_path,
            [_batch_record("req_oud", "Woont Dorpsstraat 12.", timestamp=None)],
        )

        assert summary["record_window"] == {"first": None, "last": None}
        assert all(f["record_timestamp"] is None for f in findings)


class TestStreamHerkomst:
    """Canary of productie — het veld dat de twee nachtelijke batches scheidt.

    De nachtrun schrijft elke nacht twee batches met dertig seconden ertussen.
    Zonder dit veld verschilden hun rapporten alleen in een lege recallkolom,
    en dat is een afwezige waarde als bewijs — precies wat er stukgaat zodra
    een canary-run faalt.
    """

    def test_canarybron_maakt_de_batch_canary(self, tmp_path: Path) -> None:
        batch_path = tmp_path / "shadow-batch-canary.jsonl"
        _write_jsonl(
            batch_path,
            [
                _batch_record(
                    "req_c1", "geen pii", source="shadowlab-canary"
                ),
                _batch_record(
                    "req_c2", "geen pii", source="shadowlab-canary"
                ),
            ],
        )
        summary = analyze_batch(
            batch_path, tmp_path / "findings", {}, resolve_layers(["presidio"])
        )
        assert summary["stream"] == "canary"
        assert summary["stream_counts"] == {"canary": 2, "productie": 0}
        assert summary["sources"] == {"shadowlab-canary": 2}

    def test_productiebron_zonder_injecties_is_productie(
        self, tmp_path: Path
    ) -> None:
        batch_path = tmp_path / "shadow-batch-prod.jsonl"
        _write_jsonl(
            batch_path,
            [_batch_record("req_p1", "geen pii", source="demo-app")],
        )
        summary = analyze_batch(
            batch_path, tmp_path / "findings", {}, resolve_layers(["presidio"])
        )
        assert summary["stream"] == "productie"
        assert summary["stream_counts"] == {"canary": 0, "productie": 1}

    def test_manifest_wint_van_de_oude_productiebron(
        self, tmp_path: Path
    ) -> None:
        """Canary's van vóór 01-08-2026 droegen de bron van de bronapplicatie.

        Hun ground truth staat wél in het manifest, en dat is het harde bewijs:
        alleen de canary-runner injecteert. Op de bron alleen afgaan zou de
        hele historie als productie bestempelen.
        """
        batch_path = tmp_path / "shadow-batch-oud.jsonl"
        _write_jsonl(
            batch_path,
            [_batch_record("req_oud", f"BSN {VALID_BSN}", source="demo-app")],
        )
        manifest_path = tmp_path / "canary-manifest-oud.jsonl"
        _write_jsonl(
            manifest_path, [_manifest_entry("req_oud", surface=VALID_BSN)]
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        assert summary["stream"] == "canary"

    def test_batch_zonder_bronveld_heet_onbekend(self, tmp_path: Path) -> None:
        """Nul canary-records bewijst geen productie — een lege bron nooit."""
        batch_path = tmp_path / "shadow-batch-legacy.jsonl"
        _write_jsonl(
            batch_path, [_batch_record("req_l1", "geen pii", source=None)]
        )
        summary = analyze_batch(
            batch_path, tmp_path / "findings", {}, resolve_layers(["presidio"])
        )
        assert summary["stream"] == "onbekend"
        assert summary["sources"] == {}

    def test_gemengde_batch_verdwijnt_niet_achter_een_label(
        self, tmp_path: Path
    ) -> None:
        batch_path = tmp_path / "shadow-batch-mix.jsonl"
        _write_jsonl(
            batch_path,
            [
                _batch_record("req_c", "geen pii", source="shadowlab-canary"),
                _batch_record("req_p", "geen pii", source="demo-app"),
            ],
        )
        summary = analyze_batch(
            batch_path, tmp_path / "findings", {}, resolve_layers(["presidio"])
        )
        assert summary["stream"] == "gemengd"
        assert summary["stream_counts"] == {"canary": 1, "productie": 1}
        assert summary["sources"] == {"demo-app": 1, "shadowlab-canary": 1}

    def test_bron_staat_op_elke_finding(self, tmp_path: Path) -> None:
        """Zonder bron per vondst kan een gemengde batch niet gesplitst worden."""
        batch_path = tmp_path / "shadow-batch-findings.jsonl"
        _write_jsonl(
            batch_path,
            [
                _batch_record(
                    "req_miss",
                    f"Het BSN is {VALID_BSN} en dat hoort weg.",
                    source="shadowlab-canary",
                )
            ],
        )
        manifest_path = tmp_path / "canary-manifest-findings.jsonl"
        _write_jsonl(
            manifest_path, [_manifest_entry("req_miss", surface=VALID_BSN)]
        )
        findings_dir = tmp_path / "findings"
        analyze_batch(
            batch_path,
            findings_dir,
            load_manifest_index([manifest_path]),
            resolve_layers(["presidio"]),
        )
        rows = [
            json.loads(line)
            for line in (
                findings_dir / "findings-shadow-batch-findings.jsonl"
            ).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert rows, "de gemiste canary hoort een finding op te leveren"
        assert all(r["source"] == "shadowlab-canary" for r in rows)

    def test_classify_stream_zonder_bronveld(self) -> None:
        assert classify_stream(0, 3, sources_seen=False) == "onbekend"
        assert classify_stream(0, 3, sources_seen=True) == "productie"
        assert classify_stream(3, 0, sources_seen=True) == "canary"
        assert classify_stream(3, 1, sources_seen=True) == "gemengd"
        # Een canary-record zonder bronveld (manifest-bewijs) telt gewoon mee.
        assert classify_stream(3, 0, sources_seen=False) == "canary"


def _silent_layer(_text: str, _record: dict) -> list[dict]:
    return []


class TestRedactieUitlijning:
    """Redactor-spans horen bij tokens, niet bij residuals.

    Waarom dit ertoe doet: shadowlab keek alleen naar wat er bleef staan.
    Over-redactie — een ziektenaam, een dosering, een briefaanhef — was
    onzichtbaar, terwijl de beslissingslijst al in elke batch zit. De
    offsets wijzen naar de originele tekst, die de VPS nooit verlaat;
    alleen de tokenvolgorde reconstruert de koppeling. Een stille
    verkeerde toewijzing is precies het soort fout dat dit project zoekt.
    """

    def _run(
        self, tmp_path: Path, records: list[dict]
    ) -> tuple[dict, list[dict]]:
        batch_path = tmp_path / "shadow-batch-redact.jsonl"
        _write_jsonl(batch_path, records)
        findings_dir = tmp_path / "findings"
        summary = analyze_batch(
            batch_path, findings_dir, {}, [("stub", _silent_layer)]
        )
        findings = [
            json.loads(line)
            for line in (findings_dir / "findings-shadow-batch-redact.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        return summary, findings

    def test_twee_spans_twee_tokens_worden_in_volgorde_gekoppeld(
        self, tmp_path: Path
    ) -> None:
        person = "<PERSON_a4f2>"
        bsn = "<NL_BSN_9c1e>"
        redacted = f"Geachte {person}, BSN {bsn} in dossier."
        person_start = redacted.index(person)
        bsn_start = redacted.index(bsn)
        spans = [
            {
                "start": 8,
                "end": 14,
                "type": "PERSON",
                "layer": "ner",
                "score": 0.85,
                "recognizer": "SpacyRecognizer",
            },
            {
                "start": 20,
                "end": 29,
                "type": "NL_BSN",
                "layer": "regex",
                "score": 1.0,
                "recognizer": "NlBsnRecognizer",
            },
        ]
        summary, findings = self._run(
            tmp_path, [_batch_record("req_ok", redacted, spans=spans)]
        )

        redactions = [f for f in findings if f.get("kind") == "redaction"]
        assert len(redactions) == 2
        assert redactions[0]["type"] == "PERSON"
        assert redactions[0]["recognizer"] == "SpacyRecognizer"
        assert redactions[0]["layer"] == "ner"
        assert redactions[0]["token_start"] == person_start
        assert redactions[0]["token_end"] == person_start + len(person)
        assert redactions[1]["type"] == "NL_BSN"
        assert redactions[1]["recognizer"] == "NlBsnRecognizer"
        assert redactions[1]["token_start"] == bsn_start
        assert redactions[1]["token_end"] == bsn_start + len(bsn)

        masked = mask_tokens(redacted)
        assert redactions[0]["snippet"] == snippet(
            masked, person_start, person_start + len(person)
        )
        assert redactions[1]["snippet"] == snippet(
            masked, bsn_start, bsn_start + len(bsn)
        )
        assert "#" * len(person) in redactions[0]["snippet"]
        assert person not in redactions[0]["snippet"]
        assert "Geachte" in redactions[0]["snippet"]
        assert summary["redactions"]["total"] == 2
        assert summary["redactions"]["unaligned_records"] == 0
        assert summary["redactions"]["by_recognizer"] == {
            "NlBsnRecognizer": 1,
            "SpacyRecognizer": 1,
        }
        assert summary["redactions"]["by_type"] == {"NL_BSN": 1, "PERSON": 1}
        assert summary["redactions"]["by_layer"] == {"ner": 1, "regex": 1}
        assert summary["redactions"]["by_score_bucket"]["0.8-0.9"] == 1
        assert summary["redactions"]["by_score_bucket"]["0.9-1.0"] == 1
        # Token-offsets horen bij redacted_text, niet bij een ander alfabet.
        assert list(TOKEN_PATTERN.finditer(redacted))[0].start() == person_start

    def test_afwijkend_aantal_levert_geen_redaction_en_telt_als_unaligned(
        self, tmp_path: Path
    ) -> None:
        """Liever niets toewijzen dan de verkeerde span aan het verkeerde token."""
        redacted = "Hallo <PERSON_a4f2> en <NL_BSN_9c1e>."
        spans = [
            {
                "start": 6,
                "end": 12,
                "type": "PERSON",
                "layer": "ner",
                "score": 0.85,
                "recognizer": "SpacyRecognizer",
            }
        ]
        summary, findings = self._run(
            tmp_path, [_batch_record("req_scheef", redacted, spans=spans)]
        )

        assert not any(f.get("kind") == "redaction" for f in findings)
        assert summary["redactions"]["total"] == 0
        assert summary["redactions"]["unaligned_records"] == 1

    def test_record_zonder_spans_veld_faalt_niet(self, tmp_path: Path) -> None:
        """Oude batches droegen het veld niet; die mogen de analyse niet laten vallen."""
        record = {
            "request_id": "req_oud",
            "vault_id": "shadowlab-test",
            "redacted_text": "Hallo <PERSON_a4f2>.",
            "source": "demo-app",
            "timestamp": "2026-07-16 10:00:00",
        }
        summary, findings = self._run(tmp_path, [record])

        assert summary["entries"] == 1
        assert not any(f.get("kind") == "redaction" for f in findings)
        assert summary["redactions"]["total"] == 0
        assert summary["redactions"]["unaligned_records"] == 0

    def test_redaction_entries_blazen_residual_count_niet_op(
        self, tmp_path: Path
    ) -> None:
        """Over-redactie is geen lek; de residual-telling meet alleen wat bleef staan."""
        redacted = "Geachte <PERSON_a4f2>, tot ziens."
        spans = [
            {
                "start": 8,
                "end": 14,
                "type": "PERSON",
                "layer": "ner",
                "score": 0.55,
                "recognizer": "SpacyRecognizer",
            }
        ]
        summary, findings = self._run(
            tmp_path, [_batch_record("req_over", redacted, spans=spans)]
        )

        assert summary["redactions"]["total"] == 1
        assert summary["residual_count"] == 0
        redactions = [f for f in findings if f.get("kind") == "redaction"]
        assert len(redactions) == 1
        assert redactions[0]["canary"] is False
        assert summary["redactions"]["by_score_bucket"]["0.0-0.6"] == 1


def test_mask_finding_is_not_a_residual() -> None:
    """Een vondst op de maskering van de redactor is geen doorgekomen PII.

    Een model dat ``BSN ###############`` leest meldt keurig "hier staat een
    BSN" — terwijl dat masker juist het bewijs is dát de BSN weg is. In de
    canary-stroom was 69% van alle residuals van dit soort; ze telden
    allemaal mee in ``residual_count`` en in de vals-positief-kant van het
    gate-ijkpunt.
    """
    from shadowlab.analyze.pipeline import is_mask_finding

    tekst = "BSN ###############"
    assert is_mask_finding(tekst, 0, len(tekst)) is True


def test_a_name_next_to_a_token_stays_a_residual() -> None:
    """De grens op 50%: een naam pál naast een token is een echt lek.

    Precies dat patroon zat in bijna alle bevestigde lekken — de
    redactor haalde de buren weg en liet de naam staan. Die mogen hier nooit
    onder de maskerregel vallen.
    """
    from shadowlab.analyze.pipeline import is_mask_finding

    assert is_mask_finding("Jan Bakker ####", 0, 10) is False


def test_text_without_a_mask_run_is_never_a_mask_finding() -> None:
    from shadowlab.analyze.pipeline import is_mask_finding

    assert is_mask_finding("Marieke de Vries", 0, 16) is False


def test_old_manifests_without_a_template_set_count_as_generation_one() -> None:
    """Manifesten van vóór 18-08-2026 dragen het veld niet.

    Die stilzwijgend als de huidige generatie tellen zou de breuk in de
    trendlijn juist onzichtbaar maken.
    """
    import json

    from shadowlab.analyze.pipeline import load_manifest_index

    entry = {
        "request_id": "r1",
        "difficulty": "plain",
        "injections": [{"type": "PERSON", "surface": "Jan Bakker"}],
    }
    path = Path(__file__).parent / "_tmp-manifest.jsonl"
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    try:
        index = load_manifest_index([path])
    finally:
        path.unlink()

    assert index["r1"][0]["template_set"] == 1
