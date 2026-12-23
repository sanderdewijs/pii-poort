"""
Tests for POST /v1/verify — independent residual-PII gate.

Fast tests never load GLiNER. Integration tests require
``PII_GLINER_TESTS=1`` and a working ``gliner`` install + HF cache.
"""

from __future__ import annotations

import base64
import os
import re

import pytest
from fastapi.testclient import TestClient

from app.gliner_scan import GlinerFinding, verify_threshold

_GLINER_TESTS = os.environ.get("PII_GLINER_TESTS", "").strip().lower() in {
    "1",
    "true",
    "yes",
}

_TOKEN_RE = re.compile(r"<([A-Z][A-Z0-9_]*_[0-9a-f]{4,16})>")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path) -> TestClient:
    monkeypatch.setenv("PII_TOKEN", "test-token-123")
    monkeypatch.setenv("PII_MASTER_KEY", base64.b64encode(b"x" * 32).decode())
    monkeypatch.setenv("VAULT_DB_PATH", str(tmp_path / "vault.db"))
    import app.main as main

    main._vault = None
    return TestClient(main.app)


# ---------------------------------------------------------------------------
# Always-run — no model
# ---------------------------------------------------------------------------


def test_verify_requires_token(client: TestClient) -> None:
    r = client.post("/v1/verify", json={"text": "hi"})
    assert r.status_code == 401


def test_verify_rejects_wrong_token(client: TestClient) -> None:
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "wrong"},
        json={"text": "hi"},
    )
    assert r.status_code == 401


def test_verify_empty_text_is_clean_without_gliner(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty text short-circuits before the gliner availability check."""
    monkeypatch.setattr("app.main.gliner_importable", lambda: False)
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": ""},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "clean"
    assert body["suspicions"] == []
    assert body["request_id"].startswith("req_")


def test_verify_schema_rejects_oversized_text(client: TestClient) -> None:
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "x" * 200_001},
    )
    assert r.status_code == 422


def test_verify_schema_requires_text_field(client: TestClient) -> None:
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={},
    )
    assert r.status_code == 422


def test_verify_503_when_gliner_unavailable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.main.gliner_importable", lambda: False)
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "Nog wat tekst met restlek?"},
    )
    assert r.status_code == 503
    detail = r.json()["detail"]
    assert "requirements-gliner.txt" in detail
    assert "GLiNER" in detail or "gliner" in detail.lower()


def test_verify_masks_tokens_before_scan(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scan must see # fillers, not raw <TYPE_hex> tokens."""
    seen_texts: list[str] = []

    def fake_scan(text: str, **kwargs):
        seen_texts.append(text)
        # Flag any unmasked token as a hit — must not fire after masking.
        findings: list[GlinerFinding] = []
        for match in _TOKEN_RE.finditer(text):
            findings.append(
                GlinerFinding(
                    start=match.start(),
                    end=match.end(),
                    type="PERSON",
                    score=0.99,
                )
            )
        return findings

    monkeypatch.setattr("app.main.gliner_importable", lambda: True)
    monkeypatch.setattr("app.main.scan_text", fake_scan)

    redacted = "Cliënt <PERSON_a4f2> belt terug over dosering."
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": redacted},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "clean"
    assert body["suspicions"] == []
    assert len(seen_texts) == 1
    assert "<PERSON_a4f2>" not in seen_texts[0]
    assert "#" * len("<PERSON_a4f2>") in seen_texts[0]
    assert len(seen_texts[0]) == len(redacted)


def test_verify_status_suspect_when_scan_returns_hits(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.main.gliner_importable", lambda: True)

    def fake_scan(text: str, **kwargs):
        return [
            GlinerFinding(start=10, end=22, type="ADDRESS", score=0.91),
        ]

    monkeypatch.setattr("app.main.scan_text", fake_scan)
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "Woont op Kerkstraat 8 nog steeds."},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "suspect"
    assert len(body["suspicions"]) == 1
    hit = body["suspicions"][0]
    assert hit == {
        "start": 10,
        "end": 22,
        "type": "ADDRESS",
        "score": 0.91,
    }
    # No snippet / text payload beyond offsets.
    assert "snippet" not in hit
    assert "text" not in hit


def test_verify_status_clean_when_scan_empty(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.main.gliner_importable", lambda: True)
    monkeypatch.setattr("app.main.scan_text", lambda text, **kwargs: [])
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "Alleen tokens <PERSON_a4f2> hier."},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "clean"
    assert body["suspicions"] == []


def test_verify_threshold_env_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_VERIFY_THRESHOLD", raising=False)
    assert verify_threshold() == 0.6
    monkeypatch.setenv("PII_VERIFY_THRESHOLD", "0.75")
    assert verify_threshold() == 0.75
    monkeypatch.setenv("PII_VERIFY_THRESHOLD", "not-a-float")
    assert verify_threshold() == 0.6


def test_verify_passes_threshold_to_scan(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_scan(text: str, **kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setenv("PII_VERIFY_THRESHOLD", "0.72")
    monkeypatch.setattr("app.main.gliner_importable", lambda: True)
    monkeypatch.setattr("app.main.scan_text", fake_scan)
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "iets"},
    )
    assert r.status_code == 200
    assert captured.get("threshold") == 0.72


# ---------------------------------------------------------------------------
# Gated integration — real GLiNER model
# ---------------------------------------------------------------------------


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_verify_real_suspect_on_unredacted_address(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PII_VERIFY_THRESHOLD", raising=False)
    text = (
        "Notitie: cliënt <PERSON_a4f2> woont op Kerkstraat 8 "
        "en komt volgende week."
    )
    surface = "Kerkstraat 8"
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": text},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "suspect"
    assert body["suspicions"], body
    addr_start = text.index(surface)
    addr_end = addr_start + len(surface)
    overlapping = [
        s
        for s in body["suspicions"]
        if s["type"] in {"ADDRESS", "LOCATION"}
        and not (s["end"] <= addr_start or s["start"] >= addr_end)
    ]
    assert overlapping, (
        f"expected ADDRESS overlapping {surface!r}; got {body['suspicions']!r}"
    )


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_verify_real_clean_on_token_only_text(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PII_VERIFY_THRESHOLD", raising=False)
    text = "Gesprek met <PERSON_a4f2> over dosering en vervolgafspraak."
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": text},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "clean", body
    assert body["suspicions"] == []


@pytest.mark.gliner
@pytest.mark.skipif(
    not _GLINER_TESTS,
    reason="set PII_GLINER_TESTS=1 to run GLiNER integration tests",
)
def test_verify_real_clean_prednison_denylist(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PII_VERIFY_THRESHOLD", raising=False)
    text = "Ik gebruik prednison 5 mg"
    r = client.post(
        "/v1/verify",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": text},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "clean", body
    assert body["suspicions"] == []
