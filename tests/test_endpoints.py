"""
HTTP-level smoke tests that don't require spaCy. The full endpoint
behavior (with real NER) is exercised manually against ``docker compose
up`` because loading nl_core_news_lg in CI would be heavy.
"""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path) -> TestClient:
    monkeypatch.setenv("PII_TOKEN", "test-token-123")
    monkeypatch.setenv("PII_MASTER_KEY", base64.b64encode(b"x" * 32).decode())
    monkeypatch.setenv("VAULT_DB_PATH", str(tmp_path / "vault.db"))
    # Reset the singleton vault so each test gets its own DB.
    import app.main as main

    main._vault = None
    return TestClient(main.app)


def test_healthz_is_public(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_pseudonymize_requires_token(client: TestClient) -> None:
    r = client.post(
        "/v1/pseudonymize",
        json={"text": "hi", "vault_id": "v1"},
    )
    assert r.status_code == 401


def test_pseudonymize_rejects_wrong_token(client: TestClient) -> None:
    r = client.post(
        "/v1/pseudonymize",
        headers={"X-PII-Token": "wrong"},
        json={"text": "hi", "vault_id": "v1"},
    )
    assert r.status_code == 401


def test_empty_text_short_circuits(client: TestClient) -> None:
    r = client.post(
        "/v1/pseudonymize",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "", "vault_id": "v1"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["redacted_text"] == ""
    assert body["spans"] == []
    assert body["vault_id"] == "v1"
    assert body["request_id"].startswith("req_")


def test_depseudonymize_empty_text_short_circuits(client: TestClient) -> None:
    r = client.post(
        "/v1/depseudonymize",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "", "vault_id": "v1"},
    )
    assert r.status_code == 200
    assert r.json() == {"restored_text": ""}


def test_analyze_empty_text_short_circuits(client: TestClient) -> None:
    r = client.post(
        "/v1/analyze",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": ""},
    )
    assert r.status_code == 200
    assert r.json() == {"spans": []}


captured_entities: dict[str, object] = {}


@pytest.fixture
def no_ner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the analyzer so the manifest layer can be tested end-to-end
    without paying the nl_core_news_lg load."""

    captured_entities.clear()

    class StubAnalyzer:
        def get_supported_entities(self, language: str | None = None) -> list:
            return ["PERSON", "NL_POSTCODE", "NL_BSN"]

        def analyze(self, **kwargs) -> list:
            captured_entities["entities"] = kwargs.get("entities")
            return []

    import app.main as main

    monkeypatch.setattr(main, "get_analyzer", lambda: StubAnalyzer())


def test_known_entities_are_redacted_end_to_end(client: TestClient, no_ner) -> None:
    r = client.post(
        "/v1/pseudonymize",
        headers={"X-PII-Token": "test-token-123"},
        json={
            "text": "Namens De Boer wordt bezwaar gemaakt.",
            "vault_id": "case_1",
            "known_entities": [{"type": "PERSON", "values": ["De Boer"]}],
        },
    )

    assert r.status_code == 200
    body = r.json()
    assert "De Boer" not in body["redacted_text"]
    assert body["spans"][0]["layer"] == "manifest"
    assert body["spans"][0]["type"] == "PERSON"


def test_geboortedatum_uit_manifest_overleeft_redact_date_time_uit(
    client: TestClient, no_ner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """De manifestlaag mag niet onder de DATE_TIME-schakelaar vallen.

    De bronapplicatie stuurt de geboortedatum mee als `known_entities` van
    type DATE_TIME. Een installatie kan met REDACT_DATE_TIME=false draaien zodat de tijdlijn
    van de klachten ("in 2006 … in 2009") voor een extern model leesbaar
    blijft. Die schakelaar hoort alleen Presidio te raken; het anker van de
    cliënt komt uit het manifest en moet altijd weg
    (`docs/datum-operator-ontwerp.md` §1). Zonder deze test verdwijnt
    die dekking stil als iemand `filter_entities` ooit ook op het manifest
    toepast — en stil is de duurste fout.
    """
    monkeypatch.setenv("REDACT_DATE_TIME", "false")

    r = client.post(
        "/v1/pseudonymize",
        headers={"X-PII-Token": "test-token-123"},
        json={
            "text": "Cliënt, geboren 14 maart 1965, meldt klachten sinds 2006 en 2009.",
            "vault_id": "case_dob",
            "known_entities": [
                {"type": "DATE_TIME", "values": ["14-03-1965", "14 maart 1965"],
                 "canonical": "14-03-1965"}
            ],
        },
    )

    assert r.status_code == 200
    body = r.json()
    assert "14 maart 1965" not in body["redacted_text"]
    dob = [sp for sp in body["spans"] if sp["type"] == "DATE_TIME"]
    assert len(dob) == 1 and dob[0]["layer"] == "manifest"
    # De schakelaar heeft wél gewerkt waar hij hoort te werken: Presidio kreeg
    # DATE_TIME niet te zoeken, en de losse jaartallen staan er nog.
    assert "DATE_TIME" not in (captured_entities.get("entities") or [])
    assert "2006" in body["redacted_text"] and "2009" in body["redacted_text"]


def test_analyze_reports_manifest_layer(client: TestClient, no_ner) -> None:
    r = client.post(
        "/v1/analyze",
        headers={"X-PII-Token": "test-token-123"},
        json={
            "text": "Namens De Boer wordt bezwaar gemaakt.",
            "known_entities": [{"type": "PERSON", "values": ["De Boer"]}],
        },
    )

    assert r.status_code == 200
    spans = r.json()["spans"]
    assert len(spans) == 1
    assert spans[0]["layer"] == "manifest"


def test_known_entities_are_optional(client: TestClient, no_ner) -> None:
    r = client.post(
        "/v1/pseudonymize",
        headers={"X-PII-Token": "test-token-123"},
        json={"text": "Niets bijzonders hier.", "vault_id": "case_1"},
    )

    assert r.status_code == 200
    assert r.json()["redacted_text"] == "Niets bijzonders hier."


def test_excluded_entity_types_reaches_the_analyzer(client: TestClient, no_ner) -> None:
    r = client.post(
        "/v1/pseudonymize",
        headers={"X-PII-Token": "test-token-123"},
        json={
            "text": "Paracetamol 1000mg per dag.",
            "vault_id": "case_1",
            "excluded_entity_types": ["NL_POSTCODE"],
        },
    )

    assert r.status_code == 200
    assert "NL_POSTCODE" not in captured_entities["entities"]
    assert "PERSON" in captured_entities["entities"]
