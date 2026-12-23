"""Layer C (Ollama dual-pass): fake-transport tests + gated real-model smoke.

Default suite never hits the network. Integration is gated by
``SHADOWLAB_OLLAMA_TESTS=1`` and skips cleanly when Ollama is unreachable.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from shadowlab.analyze.layer_ollama import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    PASS1_PROMPT,
    build_pass_prompt,
    create_ollama_layer,
    parse_ollama_findings_payload,
    shadowlab_ollama_url,
)
from shadowlab.analyze.pipeline import (
    AVAILABLE_LAYERS,
    analyze_batch,
    load_manifest_index,
    resolve_layers,
)

_OLLAMA_TESTS = os.environ.get("SHADOWLAB_OLLAMA_TESTS", "").strip().lower() in {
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


def _findings_response(findings: list[dict]) -> httpx.Response:
    body = {"message": {"content": json.dumps({"findings": findings})}}
    return httpx.Response(200, json=body)


def _make_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ping_ok_then(chat_handler):
    """Handler: GET /api/version → ok; POST /api/chat → chat_handler(request)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/api/version"):
            return httpx.Response(200, json={"version": "0.0-test"})
        if request.method == "POST" and request.url.path.endswith("/api/chat"):
            return chat_handler(request)
        return httpx.Response(404, json={"error": "unexpected path"})

    return handler


# ---------------------------------------------------------------------------
# Prompt / parse helpers
# ---------------------------------------------------------------------------


class TestPromptsAndParse:
    def test_pass_prompts_contain_json_contract_and_chunk(self) -> None:
        chunk = "BSN 999990123 van Jan."
        p1 = build_pass_prompt(1, chunk)
        p2 = build_pass_prompt(2, chunk)
        assert "vind alle persoonsgegevens" in p1
        assert chunk in p1
        assert '"findings"' in p1
        assert "letterlijke substring" in p1
        assert "BSN-vormen" in p2
        assert "tussenvoegsels" in p2
        assert "postcode" in p2.lower() or "Postcode" in p2
        assert chunk in p2
        # Template constants keep {{chunk}} placeholder (format insert point).
        assert "{chunk}" in PASS1_PROMPT or "{{chunk}}" in PASS1_PROMPT
        assert "findings" in p1 and "findings" in p2

    def test_strip_think_wrapper_before_json(self) -> None:
        content = (
            "<think>ik redeneer even</think>\n"
            + json.dumps(
                {
                    "findings": [
                        {
                            "type": "NL_BSN",
                            "quote": "999990123",
                            "motivatie": "BSN",
                        }
                    ]
                }
            )
        )
        findings = parse_ollama_findings_payload(content)
        assert findings is not None
        assert findings[0]["quote"] == "999990123"

    def test_malformed_json_returns_none(self) -> None:
        assert parse_ollama_findings_payload("niet-json {{{") is None
        assert parse_ollama_findings_payload("") is None


# ---------------------------------------------------------------------------
# Fake transport
# ---------------------------------------------------------------------------


class TestFakeOllamaLayer:
    def test_dual_pass_union_dedupe_and_offsets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Pass 1 and 2 each contribute; same span dedupes with passes=[1,2]."""
        text = "Notitie: BSN 999990123 en Jan Jansen belt morgen."
        bsn = "999990123"
        name = "Jan Jansen"
        bsn_start = text.index(bsn)
        name_start = text.index(name)

        chat_calls: list[dict] = []

        def chat_handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            content = payload["messages"][0]["content"]
            chat_calls.append(payload)
            # Pass 1: only BSN; pass 2: BSN + name (union + pass tracking).
            if "vind alle persoonsgegevens" in content:
                return _findings_response(
                    [
                        {
                            "type": "NL_BSN",
                            "quote": bsn,
                            "motivatie": "negen cijfers",
                        }
                    ]
                )
            return _findings_response(
                [
                    {
                        "type": "NL_BSN",
                        "quote": bsn,
                        "motivatie": "BSN-vorm",
                    },
                    {
                        "type": "PERSON",
                        "quote": name,
                        "motivatie": "naam",
                    },
                ]
            )

        client = _make_client(_ping_ok_then(chat_handler))
        layer = create_ollama_layer(client=client, base_url="http://ollama.test")
        findings = layer(text, {"request_id": "req_union"})

        assert len(chat_calls) == 2  # one chunk × two passes
        assert all(c["options"]["temperature"] == 0 for c in chat_calls)
        assert all(c["format"] == "json" for c in chat_calls)
        assert all(c["stream"] is False for c in chat_calls)

        by_type = {f["type"]: f for f in findings}
        assert set(by_type) == {"NL_BSN", "PERSON"}

        bsn_hit = by_type["NL_BSN"]
        assert bsn_hit["layer"] == "ollama"
        assert bsn_hit["start"] == bsn_start
        assert bsn_hit["end"] == bsn_start + len(bsn)
        assert text[bsn_hit["start"] : bsn_hit["end"]] == bsn
        assert bsn_hit["score"] == 0.0
        assert bsn_hit["passes"] == [1, 2]

        name_hit = by_type["PERSON"]
        assert name_hit["start"] == name_start
        assert name_hit["end"] == name_start + len(name)
        assert name_hit["passes"] == [2]
        assert name in name_hit["snippet"]

    def test_chunk_offset_remap_across_chunks(self) -> None:
        """Quote found only in a later chunk maps to full-text offsets."""
        pad = ("blok " * ((CHUNK_SIZE // 5) + 20)).rstrip()
        target = "Kerkstraat 8"
        text = pad + " " + target + " einde"
        target_start = text.index(target)
        assert target_start > CHUNK_SIZE // 2

        def chat_handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            content = payload["messages"][0]["content"]
            # Extract chunk after "Tekst:\n"
            chunk = content.split("Tekst:\n", 1)[-1]
            if target not in chunk:
                return _findings_response([])
            return _findings_response(
                [
                    {
                        "type": "ADDRESS",
                        "quote": target,
                        "motivatie": "adres",
                    }
                ]
            )

        client = _make_client(_ping_ok_then(chat_handler))
        layer = create_ollama_layer(client=client, base_url="http://ollama.test")
        findings = layer(text, {"request_id": "req_chunk"})
        addr = [f for f in findings if f["type"] == "ADDRESS"]
        assert addr, f"expected ADDRESS finding; got {findings!r}"
        # Dedupe across overlapping chunks that both contain the target.
        assert len(addr) == 1
        hit = addr[0]
        assert hit["start"] == target_start
        assert hit["end"] == target_start + len(target)
        assert text[hit["start"] : hit["end"]] == target
        assert CHUNK_OVERLAP == 200

    def test_hallucinated_quote_discarded_and_counted(self) -> None:
        text = "Cliënt belt later terug over de afspraak."

        def chat_handler(request: httpx.Request) -> httpx.Response:
            return _findings_response(
                [
                    {
                        "type": "PERSON",
                        "quote": "Compleet verzonnen naam",
                        "motivatie": "hallucinatie",
                    },
                    {
                        "type": "NL_PHONE",
                        "quote": "06-00000000",
                        "motivatie": "niet in tekst",
                    },
                ]
            )

        client = _make_client(_ping_ok_then(chat_handler))
        layer = create_ollama_layer(client=client, base_url="http://ollama.test")
        findings = layer(text, {"request_id": "req_hallu"})
        assert findings == []
        # 2 hallucinated quotes × 2 passes
        assert layer.stats["discarded"] == 4  # type: ignore[attr-defined]
        assert layer.stats["parse_failures"] == 0  # type: ignore[attr-defined]

    def test_malformed_json_one_pass_other_still_counts(self) -> None:
        text = "BSN 999990123 staat nog in de notitie."
        bsn = "999990123"

        def chat_handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            content = payload["messages"][0]["content"]
            if "vind alle persoonsgegevens" in content:
                # Malformed body content (valid HTTP, broken JSON payload).
                return httpx.Response(
                    200,
                    json={"message": {"content": "dit is geen json {{{"}},
                )
            return _findings_response(
                [
                    {
                        "type": "NL_BSN",
                        "quote": bsn,
                        "motivatie": "pass 2",
                    }
                ]
            )

        client = _make_client(_ping_ok_then(chat_handler))
        layer = create_ollama_layer(client=client, base_url="http://ollama.test")
        findings = layer(text, {"request_id": "req_parse"})
        assert len(findings) == 1
        assert findings[0]["type"] == "NL_BSN"
        assert findings[0]["passes"] == [2]
        assert layer.stats["parse_failures"] == 1  # type: ignore[attr-defined]

    def test_think_prefixed_response_accepted(self) -> None:
        text = "E-mail is jan@example.com voor contact."
        quote = "jan@example.com"

        def chat_handler(request: httpx.Request) -> httpx.Response:
            payload = {
                "findings": [
                    {
                        "type": "EMAIL_ADDRESS",
                        "quote": quote,
                        "motivatie": "e-mail",
                    }
                ]
            }
            wrapped = "<think>even nadenken</think>\n" + json.dumps(payload)
            return httpx.Response(200, json={"message": {"content": wrapped}})

        client = _make_client(_ping_ok_then(chat_handler))
        layer = create_ollama_layer(client=client, base_url="http://ollama.test")
        findings = layer(text, {"request_id": "req_think"})
        assert any(f["type"] == "EMAIL_ADDRESS" for f in findings)
        assert findings[0]["start"] == text.index(quote)

    def test_unreachable_ping_raises_dutch_runtime_error(self) -> None:
        base = "http://ollama-down.test:11434"

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        client = _make_client(handler)
        with pytest.raises(RuntimeError, match="Ollama niet bereikbaar") as exc:
            create_ollama_layer(client=client, base_url=base)
        assert base in str(exc.value)
        assert "ollama serve" in str(exc.value)

    def test_layer_stats_surface_in_batch_summary(self, tmp_path: Path) -> None:
        text = "Hallo wereld zonder PII."

        def chat_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"message": {"content": "BROKEN"}},
            )

        client = _make_client(_ping_ok_then(chat_handler))
        layer = create_ollama_layer(client=client, base_url="http://ollama.test")

        batch_path = tmp_path / "shadow-batch-ollama-stats.jsonl"
        _write_jsonl(
            batch_path,
            [
                {
                    "request_id": "req_stats",
                    "vault_id": "shadowlab-test",
                    "source": "demo-app",
                    "timestamp": "2026-08-01 10:00:00",
                    "spans": [],
                    "redacted_text": text,
                }
            ],
        )
        summary = analyze_batch(
            batch_path,
            tmp_path / "findings",
            {},
            [("ollama", layer)],
        )
        assert "layer_stats" in summary
        assert summary["layer_stats"]["ollama"]["parse_failures"] == 2  # 2 passes
        assert summary["layer_stats"]["ollama"]["discarded"] == 0


class TestResolveListsOllama:
    def test_ollama_registered(self) -> None:
        assert "ollama" in AVAILABLE_LAYERS

    def test_unknown_layer_lists_ollama(self) -> None:
        with pytest.raises(ValueError, match="niet beschikbaar") as exc:
            resolve_layers(["does_not_exist"])
        msg = str(exc.value)
        assert "presidio" in msg
        assert "gliner" in msg
        assert "ollama" in msg


# ---------------------------------------------------------------------------
# Real model (gated)
# ---------------------------------------------------------------------------


def _ollama_version_reachable() -> bool:
    url = f"{shadowlab_ollama_url()}/api/version"
    try:
        with httpx.Client(timeout=5.0) as client:
            response = client.get(url)
            return response.status_code == 200
    except Exception:
        return False


@pytest.mark.ollama
@pytest.mark.skipif(
    not _OLLAMA_TESTS,
    reason="set SHADOWLAB_OLLAMA_TESTS=1 to run Ollama integration tests",
)
def test_real_ollama_catches_bsn_union(tmp_path: Path) -> None:
    """Small one-chunk record: unredacted BSN (+ name) must be substring-found."""
    if not _ollama_version_reachable():
        pytest.skip(
            f"Ollama niet bereikbaar op {shadowlab_ollama_url()} "
            "(draait `ollama serve`?)"
        )

    text = "Notitie: BSN 999990123 van Jan Jansen, geen verdere bijzonderheden."
    bsn = "999990123"
    batch_path = tmp_path / "shadow-batch-ollama-real.jsonl"
    _write_jsonl(
        batch_path,
        [
            {
                "request_id": "req_ollama_real",
                "vault_id": "shadowlab-test",
                "source": "demo-app",
                "timestamp": "2026-08-01 10:00:00",
                "spans": [],
                "redacted_text": text,
            }
        ],
    )
    manifest_path = tmp_path / "canary-manifest-ollama-real.jsonl"
    _write_jsonl(
        manifest_path,
        [
            {
                "manifest_version": 1,
                "request_id": "req_ollama_real",
                "vault_id": "shadowlab-test",
                "source": "demo-app",
                "timestamp": "2026-08-01T10:00:00+00:00",
                "template_id": "bsn_plain",
                "difficulty": "plain",
                "injections": [
                    {
                        "type": "NL_BSN",
                        "canonical": bsn,
                        "surface": bsn,
                        "start": 0,
                    }
                ],
            }
        ],
    )
    findings_dir = tmp_path / "findings"
    layers = resolve_layers(["ollama"])
    summary = analyze_batch(
        batch_path,
        findings_dir,
        load_manifest_index([manifest_path]),
        layers,
    )

    findings = [
        json.loads(line)
        for line in (findings_dir / "findings-shadow-batch-ollama-real.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    ollama_hits = [f for f in findings if f.get("layer") == "ollama"]
    assert ollama_hits, f"expected Ollama findings; got {findings!r}"

    covered = any(
        text[int(f["start"]) : int(f["end"])] == bsn
        or bsn in str(f.get("snippet", ""))
        or (
            int(f["start"]) <= text.index(bsn)
            and int(f["end"]) >= text.index(bsn) + len(bsn)
        )
        for f in ollama_hits
    )
    assert covered, f"Ollama union should cover BSN {bsn!r}; hits={ollama_hits!r}"

    # Every finding quote must be a verified substring (score always 0.0).
    for hit in ollama_hits:
        assert hit["score"] == 0.0
        assert text[int(hit["start"]) : int(hit["end"])]
        assert "passes" in hit

    assert summary["layers"] == ["ollama"]
    assert "layer_stats" in summary
    assert "ollama" in summary["layer_stats"]
