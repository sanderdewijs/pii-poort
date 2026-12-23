"""
Shadow log: the opt-in dry-run recorder used to measure how watertight
redaction actually is. Off by default; encrypted at rest when on.
"""

from __future__ import annotations

import json

import pytest

from app.audit import log_shadow, shadow_log_enabled
from app.pseudonymizer import PseudonymizedSpan
from app.vault import Vault


def _span() -> PseudonymizedSpan:
    return PseudonymizedSpan(
        start=0,
        end=7,
        type="PERSON",
        token="PERSON_abc123",  # gitleaks:allow (verzonnen)
        score=1.0,
        recognizer="manifest",
        layer="manifest",
    )


def test_shadow_log_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SHADOW_LOG_ENABLED", raising=False)
    assert shadow_log_enabled() is False


def test_disabled_shadow_log_writes_nothing(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHADOW_LOG_ENABLED", "false")

    log_shadow(
        vault=temp_vault,
        request_id="req_1",
        vault_id="case_1",
        source="test",
        spans=[_span()],
        redacted_text="<PERSON_abc123> stelt dat.",
    )

    assert temp_vault.fetch_shadow("case_1") == []


def test_enabled_shadow_log_stores_text_and_layer_metadata(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHADOW_LOG_ENABLED", "true")

    log_shadow(
        vault=temp_vault,
        request_id="req_1",
        vault_id="case_1",
        source="demo-app",
        spans=[_span()],
        redacted_text="<PERSON_abc123> stelt dat.",
    )

    entries = temp_vault.fetch_shadow("case_1")
    assert len(entries) == 1
    assert entries[0]["redacted_text"] == "<PERSON_abc123> stelt dat."
    assert entries[0]["source"] == "demo-app"

    metadata = json.loads(entries[0]["span_metadata"])
    assert metadata[0]["layer"] == "manifest"
    assert metadata[0]["type"] == "PERSON"


def test_shadow_text_is_encrypted_at_rest(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHADOW_LOG_ENABLED", "true")

    # A leaked name is exactly what this log exists to capture — so it must
    # never sit in the SQLite file as plaintext.
    log_shadow(
        vault=temp_vault,
        request_id="req_1",
        vault_id="case_1",
        source=None,
        spans=[],
        redacted_text="Jan Jansen bleef staan.",
    )

    raw = temp_vault._config.db_path.read_bytes()
    assert b"Jan Jansen" not in raw


def test_shadow_cleanup_respects_retention(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHADOW_LOG_ENABLED", "true")
    log_shadow(
        vault=temp_vault,
        request_id="req_1",
        vault_id="case_1",
        source=None,
        spans=[],
        redacted_text="iets",
    )

    # Nothing is old enough yet, and 0 disables cleanup entirely.
    assert temp_vault.cleanup_expired_shadow(30) == 0
    assert temp_vault.cleanup_expired_shadow(0) == 0
    assert len(temp_vault.fetch_shadow("case_1")) == 1
