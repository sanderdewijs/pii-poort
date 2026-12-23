"""
Score-threshold behaviour through the real AnalyzerEngine + HTTP endpoints.

Default PII_SCORE_THRESHOLD=0.4 drops bare KvK/RSIN (0.20) while keeping a
checksum-valid bare BSN (0.40). Requires nl_core_news_lg — same gate as
test_disambiguation.py.
"""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import get_analyzer, score_threshold  # noqa: E402
from app.recognizers.nl_bsn import passes_elfproef  # noqa: E402

# 8 digits, fails the BSN elfproef (padded as 087654321) so only NL_KVK
# can claim it — not NL_BSN. Empirically base score 0.20 without context.
BARE_EIGHT = "87654321"
assert not passes_elfproef(BARE_EIGHT)

# Checksum-valid BSN used elsewhere; bare pattern score is 0.40.
VALID_BSN = "999990111"
assert passes_elfproef(VALID_BSN)

# Regex-only allow-list: spaCy also tags bare digit runs as DATE_TIME (0.85),
# which is above the default threshold and would otherwise mask the KvK
# false-positive we are measuring. Manifest layer is unused here.
REGEX_ENTITIES = ["NL_KVK", "NL_BSN", "NL_RSIN", "NL_PHONE", "NL_POSTCODE", "NL_IBAN"]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path) -> TestClient:
    monkeypatch.setenv("PII_TOKEN", "test-token-123")
    monkeypatch.setenv("PII_MASTER_KEY", base64.b64encode(b"x" * 32).decode())
    monkeypatch.setenv("VAULT_DB_PATH", str(tmp_path / "vault.db"))
    monkeypatch.delenv("PII_SCORE_THRESHOLD", raising=False)
    import app.main as main

    main._vault = None
    return TestClient(main.app)


def _auth() -> dict[str, str]:
    return {"X-PII-Token": "test-token-123"}


def _analyze(
    client: TestClient,
    text: str,
    *,
    entity_types: list[str] | None = None,
) -> list[dict]:
    body: dict = {"text": text}
    if entity_types is not None:
        body["entity_types"] = entity_types
    r = client.post("/v1/analyze", headers=_auth(), json=body)
    assert r.status_code == 200
    return r.json()["spans"]


def _types_for(text: str, spans: list[dict], needle: str) -> list[str]:
    return [
        s["type"]
        for s in spans
        if text[s["start"] : s["end"]] == needle or needle in text[s["start"] : s["end"]]
    ]


def test_bare_eight_digit_number_is_not_redacted_as_kvk(client: TestClient) -> None:
    """Without context, NL_KVK scores 0.20 and falls under the default 0.4 cut."""
    text = f"Dossiernummer {BARE_EIGHT}."
    spans = _analyze(client, text, entity_types=REGEX_ENTITIES)

    assert _types_for(text, spans, BARE_EIGHT) == []

    # Endpoint dry-run must match what pseudonymize would do.
    r = client.post(
        "/v1/pseudonymize",
        headers=_auth(),
        json={
            "text": text,
            "vault_id": "case_score",
            "entity_types": REGEX_ENTITIES,
        },
    )
    assert r.status_code == 200
    assert BARE_EIGHT in r.json()["redacted_text"]


def test_eight_digit_with_kvk_context_is_redacted(client: TestClient) -> None:
    """Presidio context boost lifts NL_KVK from 0.20 to ~0.55 for plain 'kvk'."""
    # Empirically verified: "kvk 87654321" → NL_KVK 0.55; multi-word phrases
    # like "kamer van koophandel" do NOT always lift the score on this model.
    text = f"kvk {BARE_EIGHT}"
    raw = get_analyzer().analyze(
        text=text, language="nl", entities=REGEX_ENTITIES, score_threshold=0.0
    )
    kvk = [r for r in raw if r.entity_type == "NL_KVK" and text[r.start : r.end] == BARE_EIGHT]
    assert kvk, "precondition: KvK recognizer should still match with 'kvk' nearby"
    assert kvk[0].score >= score_threshold(), (
        f"context boost did not lift NL_KVK above default threshold "
        f"(score={kvk[0].score}, threshold={score_threshold()})"
    )

    spans = _analyze(client, text, entity_types=REGEX_ENTITIES)
    assert "NL_KVK" in _types_for(text, spans, BARE_EIGHT)


def test_bare_valid_bsn_still_redacted_at_default_threshold(client: TestClient) -> None:
    """Checksum-valid BSN base score is 0.40 — intentionally kept at default cut."""
    text = f"Het nummer {VALID_BSN} staat erbij."
    spans = _analyze(client, text, entity_types=REGEX_ENTITIES)

    assert "NL_BSN" in _types_for(text, spans, VALID_BSN)


def test_score_threshold_env_override_filters_low_confidence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bare landline NL_PHONE is 0.55; bare postcode is 0.50 — both drop at 0.9.
    text = "Bel me op 020-1234567 of schrijf naar 1234 AB."
    at_default = _analyze(client, text, entity_types=["NL_PHONE", "NL_POSTCODE"])
    assert any(s["type"] == "NL_PHONE" for s in at_default)
    assert any(s["type"] == "NL_POSTCODE" for s in at_default)

    monkeypatch.setenv("PII_SCORE_THRESHOLD", "0.9")
    at_high = _analyze(client, text, entity_types=["NL_PHONE", "NL_POSTCODE"])
    assert at_high == []


def test_invalid_score_threshold_falls_back_like_default(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PII_SCORE_THRESHOLD", "abc")
    assert score_threshold() == 0.4

    # Same expectation as the default: bare eight-digit stays, bare BSN goes.
    bare = f"Dossiernummer {BARE_EIGHT}."
    bare_spans = _analyze(client, bare, entity_types=REGEX_ENTITIES)
    assert _types_for(bare, bare_spans, BARE_EIGHT) == []

    bsn = f"Het nummer {VALID_BSN} staat erbij."
    bsn_spans = _analyze(client, bsn, entity_types=REGEX_ENTITIES)
    assert "NL_BSN" in _types_for(bsn, bsn_spans, VALID_BSN)
