"""Layer B (GLiNER): chunk offsets, dedupe, denylist — no real model by default.

Integration test (real model) is gated by ``PII_GLINER_TESTS=1`` and the
``gliner`` pytest marker, same as the service GLiNER suite.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from shadowlab.analyze.layer_gliner import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    chunk_text,
    create_gliner_layer,
)
from shadowlab.analyze.pipeline import (
    AVAILABLE_LAYERS,
    analyze_batch,
    load_manifest_index,
    resolve_layers,
)
from shadowlab.report import render_markdown

_GLINER_TESTS = os.environ.get("PII_GLINER_TESTS", "").strip().lower() in {
    "1",
    "true",
    "yes",
}


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


class _FakeModel:
    """Stub with the same ``predict_entities`` contract as GLiNER."""

    def __init__(self, plan: list[list[dict]] | None = None) -> None:
        # plan[i] = predictions for the i-th predict_entities call
        self.plan = plan or []
        self.calls: list[dict] = []

    def predict_entities(self, text: str, labels: list[str], threshold: float = 0.5, **kwargs):
        idx = len(self.calls)
        self.calls.append(
            {"text": text, "labels": labels, "threshold": threshold, **kwargs}
        )
        if idx < len(self.plan):
            return list(self.plan[idx])
        return []


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


class TestChunkText:
    def test_short_text_single_chunk(self) -> None:
        assert chunk_text("kort") == [(0, "kort")]

    def test_overlap_and_full_coverage(self) -> None:
        # Build text longer than CHUNK_SIZE with clear word boundaries.
        words = [f"woord{i:04d}" for i in range(200)]
        text = " ".join(words)
        assert len(text) > CHUNK_SIZE
        chunks = chunk_text(text)
        assert len(chunks) >= 2
        # First chunk starts at 0; every char is covered by at least one chunk.
        assert chunks[0][0] == 0
        covered = [False] * len(text)
        for start, chunk in chunks:
            assert text[start : start + len(chunk)] == chunk
            for i in range(start, start + len(chunk)):
                covered[i] = True
        assert all(covered)
        # Overlap: consecutive chunks share characters.
        for (s0, c0), (s1, _c1) in zip(chunks, chunks[1:], strict=False):
            assert s1 < s0 + len(c0)
            assert (s0 + len(c0)) - s1 <= CHUNK_OVERLAP + 50  # whitespace snap slack


class TestFakeGlinerLayer:
    def test_chunk_offset_mapping_second_chunk(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Entity returned relative to chunk 2 must map to full-text offsets."""
        # Force two chunks: pad so the target sits past CHUNK_SIZE.
        target = "Kerkstraat 8"
        # Ensure target starts after CHUNK_SIZE so it lands in a later chunk.
        pad = "x" * (CHUNK_SIZE + 50)
        # Use whitespace-separated pad so chunking is clean.
        pad = ("blok " * ((CHUNK_SIZE // 5) + 20)).rstrip()
        text = pad + " " + target + " einde"
        target_start = text.index(target)
        assert target_start > CHUNK_SIZE // 2

        def loader(_name: str) -> _FakeModel:
            def predict_entities(text, labels, threshold=0.5, **kwargs):
                # Only fire when the chunk contains the target; offsets local.
                if target not in text:
                    return []
                local = text.index(target)
                return [
                    {
                        "start": local,
                        "end": local + len(target),
                        "label": "address",
                        "score": 0.91,
                        "text": target,
                    }
                ]

            model = _FakeModel()
            model.predict_entities = predict_entities  # type: ignore[method-assign]
            return model

        monkeypatch.setattr(
            "shadowlab.analyze.layer_gliner._load_gliner_model", loader
        )
        layer = create_gliner_layer()
        findings = layer(text, {"request_id": "req_off"})
        assert findings, "expected a finding for Kerkstraat 8"
        hit = findings[0]
        assert hit["layer"] == "gliner"
        assert hit["type"] == "ADDRESS"
        assert hit["start"] == target_start
        assert hit["end"] == target_start + len(target)
        assert text[hit["start"] : hit["end"]] == target
        assert "Kerkstraat" in hit["snippet"]

    def test_overlap_dedupe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Same type + full-text range from two overlapping chunks → one finding."""
        text = "Naam is Jan Jansen en verder niets bijzonders hier."
        name = "Jan Jansen"
        name_start = text.index(name)

        def loader(_name: str) -> _FakeModel:
            # Always report the same entity with offsets relative to each chunk.
            def predict_entities(text, labels, threshold=0.5, **kwargs):
                if name not in text:
                    return []
                local = text.index(name)
                return [
                    {
                        "start": local,
                        "end": local + len(name),
                        "label": "person",
                        "score": 0.88,
                        "text": name,
                    }
                ]

            model = _FakeModel()
            model.predict_entities = predict_entities  # type: ignore[method-assign]
            return model

        # Force multi-chunk by lowering size via monkeypatch on chunk_text defaults
        # is awkward; instead call the layer on a long text that includes the name
        # in every overlapping chunk region.
        long_prefix = ("woord " * 180).rstrip()
        long_text = long_prefix + " " + name + " " + ("staart " * 180).rstrip()
        name_start = long_text.index(name)

        monkeypatch.setattr(
            "shadowlab.analyze.layer_gliner._load_gliner_model", loader
        )
        layer = create_gliner_layer()
        findings = layer(long_text, {"request_id": "req_dedupe"})
        person_hits = [
            f
            for f in findings
            if f["type"] == "PERSON"
            and f["start"] == name_start
            and f["end"] == name_start + len(name)
        ]
        assert len(person_hits) == 1

    def test_denylist_filtering_applied(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = "Ik gebruik prednison. Jan Jansen belt."

        def loader(_name: str) -> _FakeModel:
            model = _FakeModel(
                plan=[
                    [
                        {
                            "start": 0,
                            "end": 2,
                            "label": "person",
                            "score": 0.94,
                            "text": "Ik",
                        },
                        {
                            "start": text.index("Jan Jansen"),
                            "end": text.index("Jan Jansen") + len("Jan Jansen"),
                            "label": "person",
                            "score": 0.9,
                            "text": "Jan Jansen",
                        },
                    ]
                ]
            )
            return model

        monkeypatch.setattr(
            "shadowlab.analyze.layer_gliner._load_gliner_model", loader
        )
        layer = create_gliner_layer()
        findings = layer(text, {"request_id": "req_deny"})
        spans = [text[f["start"] : f["end"]] for f in findings]
        assert "Ik" not in spans
        assert "Jan Jansen" in spans

    def test_relation_only_gemarkeerd_niet_weggegooid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R7: de laag markeert wat /v1/verify zou laten vallen, en houdt het."""
        import spacy

        text = "Mijn man heeft koorts. Jan Jansen belt."

        def hit(needle: str) -> dict:
            start = text.index(needle)
            return {"start": start, "end": start + len(needle), "label": "person",
                    "score": 0.9, "text": needle}

        monkeypatch.setattr(
            "shadowlab.analyze.layer_gliner._load_gliner_model",
            lambda _name: _FakeModel(plan=[[hit("Mijn man"), hit("Jan Jansen")]]),
        )
        vocab = spacy.load("nl_core_news_lg").vocab
        monkeypatch.setattr("shadowlab.analyze.layer_gliner._relation_vocab", lambda: vocab)
        findings = create_gliner_layer()(text, {"request_id": "req_rel"})
        by_span = {text[f["start"]:f["end"]]: f for f in findings}
        assert set(by_span) == {"Mijn man", "Jan Jansen"}
        assert by_span["Mijn man"].get("relation_only") is True
        assert "relation_only" not in by_span["Jan Jansen"]

    def test_relation_only_zonder_vocab_niet_gemarkeerd(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = "Mijn man heeft koorts."
        monkeypatch.setattr(
            "shadowlab.analyze.layer_gliner._load_gliner_model",
            lambda _name: _FakeModel(plan=[[{"start": 0, "end": 8, "label": "person",
                                             "score": 0.9, "text": "Mijn man"}]]),
        )
        monkeypatch.setattr("shadowlab.analyze.layer_gliner._relation_vocab", lambda: None)
        findings = create_gliner_layer()(text, {"request_id": "req_rel"})
        assert len(findings) == 1
        assert "relation_only" not in findings[0]

    def test_missing_gliner_raises_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(_name: str):
            raise RuntimeError(
                "Het gliner-pakket ontbreekt. Installeer met: "
                "pip install -r requirements-gliner.txt"
            )

        monkeypatch.setattr(
            "shadowlab.analyze.layer_gliner._load_gliner_model", boom
        )
        with pytest.raises(RuntimeError, match="requirements-gliner.txt"):
            create_gliner_layer()


class TestResolveListsGliner:
    def test_gliner_registered(self) -> None:
        assert "gliner" in AVAILABLE_LAYERS


# ---------------------------------------------------------------------------
# Real model (gated)
# ---------------------------------------------------------------------------


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_real_gliner_catches_kerkstraat_and_report_disagreements(
    tmp_path: Path,
) -> None:
    """Layer B flags unredacted address; multi-layer report has disagreements."""
    text = (
        "Notitie consult: cliënt woont op Kerkstraat 8 en komt volgende week terug."
    )
    surface = "Kerkstraat 8"
    batch_path = tmp_path / "shadow-batch-gliner-real.jsonl"
    _write_jsonl(
        batch_path,
        [
            {
                "request_id": "req_addr",
                "vault_id": "shadowlab-test",
                "source": "demo-app",
                "timestamp": "2026-08-01 10:00:00",
                "spans": [],
                "redacted_text": text,
            }
        ],
    )
    manifest_path = tmp_path / "canary-manifest-gliner-real.jsonl"
    _write_jsonl(
        manifest_path,
        [
            {
                "manifest_version": 1,
                "request_id": "req_addr",
                "vault_id": "shadowlab-test",
                "source": "demo-app",
                "timestamp": "2026-08-01T10:00:00+00:00",
                "template_id": "address_plain",
                "difficulty": "plain",
                "injections": [
                    {
                        "type": "ADDRESS",
                        "canonical": surface,
                        "surface": surface,
                        "start": 0,
                    }
                ],
            }
        ],
    )
    findings_dir = tmp_path / "findings"
    layers = resolve_layers(["presidio", "gliner"])
    summary = analyze_batch(
        batch_path,
        findings_dir,
        load_manifest_index([manifest_path]),
        layers,
    )

    assert summary["layers"] == ["presidio", "gliner"]
    findings = [
        json.loads(line)
        for line in (findings_dir / "findings-shadow-batch-gliner-real.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    gliner_hits = [f for f in findings if f.get("layer") == "gliner"]
    assert gliner_hits, f"expected GLiNER findings; got {findings!r}"
    # Surface should be covered by at least one gliner span (address/location).
    covered = any(
        text[int(f["start"]) : int(f["end"])].find(surface) >= 0
        or surface in str(f.get("snippet", ""))
        or (
            int(f["start"]) <= text.index(surface)
            and int(f["end"]) >= text.index(surface) + len(surface)
        )
        for f in gliner_hits
    )
    assert covered, f"GLiNER should cover {surface!r}; hits={gliner_hits!r}"

    # Canary catch by layer B recorded when the miss is present.
    misses = [f for f in findings if f.get("kind") == "redactor_miss"]
    assert misses and misses[0]["caught"] is True
    assert "gliner" in misses[0]["caught_by"]
    assert summary["layer_catches"]["by_layer"].get("gliner", 0) >= 1

    md = render_markdown(summary, findings)
    assert "## 3. Disagreements" in md
    assert "één analysecelaag" not in md
    assert "Actieve lagen: presidio, gliner" in md or "presidio, gliner" in md
