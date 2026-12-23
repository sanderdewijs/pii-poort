"""``python -m app.opruimen``: de bewaartermijnen moeten ook echt iets doen.

Aanleiding: ``VAULT_RETENTION_DAYS`` stond in ``.env.example`` en in compose,
maar geen regel code las hem.
"""

from __future__ import annotations

import pytest

from app import opruimen
from app.vault import Vault


def _vul(vault: Vault) -> None:
    for tabel in ("mappings", "shadow_log"):
        with vault._connect() as conn:
            assert conn.execute(f"SELECT count(*) FROM {tabel}").fetchone()[0] == 0
    with vault._connect() as conn:
        for dagen in (1, 40, 100):
            conn.execute(
                "INSERT INTO mappings (vault_id, token, entity_type, encrypted_value, last_seen_at)"
                " VALUES ('v', ?, 'PERSON', x'00', datetime('now', ?))",
                (f"t{dagen}", f"-{dagen} days"),
            )
            conn.execute(
                "INSERT INTO shadow_log (request_id, vault_id, span_metadata,"
                " encrypted_redacted_text, timestamp) VALUES (?, 'v', '[]', x'00', datetime('now', ?))",
                (f"r{dagen}", f"-{dagen} days"),
            )


def _tel(vault: Vault) -> tuple[int, int]:
    with vault._connect() as conn:
        return tuple(
            conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("mappings", "shadow_log")
        )


def test_standaardtermijnen_ruimen_alleen_het_verlopene(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VAULT_RETENTION_DAYS", raising=False)
    monkeypatch.delenv("SHADOW_RETENTION_DAYS", raising=False)
    _vul(temp_vault)
    assert opruimen.main() == 0
    assert _tel(temp_vault) == (2, 1)


def test_nul_betekent_nooit(temp_vault: Vault, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VAULT_RETENTION_DAYS", "0")
    monkeypatch.setenv("SHADOW_RETENTION_DAYS", "0")
    _vul(temp_vault)
    assert opruimen.main() == 0
    assert _tel(temp_vault) == (3, 3)


def test_ongeldige_termijn_is_een_fout(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VAULT_RETENTION_DAYS", "negentig")
    _vul(temp_vault)
    assert opruimen.main() == 2
    assert "VAULT_RETENTION_DAYS" in capsys.readouterr().err
    assert _tel(temp_vault) == (3, 3)
