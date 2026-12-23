"""
Vault roundtrip + per-vault isolation. These tests don't load spaCy so
they run in milliseconds — keep them fast.
"""

from __future__ import annotations

from app.vault import Vault


def test_store_and_lookup_roundtrip(temp_vault: Vault) -> None:
    token = temp_vault.make_token("user_1", "PERSON", "Jan Jansen")
    temp_vault.store("user_1", token, "PERSON", "Jan Jansen")

    assert temp_vault.lookup("user_1", token) == "Jan Jansen"


def test_token_is_deterministic_within_vault(temp_vault: Vault) -> None:
    a = temp_vault.make_token("user_1", "PERSON", "Jan Jansen")
    b = temp_vault.make_token("user_1", "PERSON", "Jan Jansen")
    assert a == b


def test_token_differs_per_vault(temp_vault: Vault) -> None:
    a = temp_vault.make_token("user_1", "PERSON", "Jan Jansen")
    b = temp_vault.make_token("user_2", "PERSON", "Jan Jansen")
    assert a != b, "Same value across vaults must yield different tokens"


def test_lookup_with_wrong_vault_id_returns_none(temp_vault: Vault) -> None:
    token = temp_vault.make_token("user_1", "PERSON", "Jan Jansen")
    temp_vault.store("user_1", token, "PERSON", "Jan Jansen")

    # The token wasn't stored under user_2 — must not leak.
    assert temp_vault.lookup("user_2", token) is None


def test_unknown_token_returns_none(temp_vault: Vault) -> None:
    assert temp_vault.lookup("user_1", "PERSON_deadbeef") is None


def test_repeated_store_increments_occurrence_count(temp_vault: Vault) -> None:
    token = temp_vault.make_token("user_1", "PERSON", "Jan Jansen")
    temp_vault.store("user_1", token, "PERSON", "Jan Jansen")
    temp_vault.store("user_1", token, "PERSON", "Jan Jansen")
    temp_vault.store("user_1", token, "PERSON", "Jan Jansen")

    with temp_vault._connect() as conn:  # noqa: SLF001 — testing internals
        row = conn.execute(
            "SELECT occurrence_count FROM mappings WHERE vault_id=? AND token=?",
            ("user_1", token),
        ).fetchone()
    assert row[0] == 3


def test_audit_log_persists(temp_vault: Vault) -> None:
    temp_vault.log_audit(
        request_id="req_abc",
        vault_id="user_1",
        source="test",
        entity_counts='{"PERSON": 2}',
    )
    with temp_vault._connect() as conn:  # noqa: SLF001
        row = conn.execute(
            "SELECT vault_id, source, entity_counts FROM audit_log WHERE request_id=?",
            ("req_abc",),
        ).fetchone()
    assert row == ("user_1", "test", '{"PERSON": 2}')
