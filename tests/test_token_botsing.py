"""Twee waarden mogen nooit hetzelfde token krijgen.

Een token is een afgekapte HMAC van 24 bit, dus in een grote kluis komen
botsingen voor (50% kans rond 4.800 namen). Tot 23-12-2026 hield ``store`` dan
stil de eerste waarde vast: de tweede persoon werd terugvertaald als de eerste.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import vault as vault_module
from app.pseudonymizer import TOKEN_PATTERN, restore_text
from app.vault import TOKEN_LENGTH_HEX, Vault, VaultConfig


@pytest.fixture
def botsend_paar(temp_vault: Vault) -> tuple[str, str]:
    """Zoek met de echte HMAC twee verzonnen waarden met hetzelfde korte token."""
    gezien: dict[str, str] = {}
    sleutel = temp_vault._vault_key("v")
    temp_vault._vault_key = lambda _vault_id: sleutel  # HKDF eenmaal; scheelt seconden
    for i in range(60_000):
        waarde = f"Naam {i}"
        token = temp_vault.make_token("v", "PERSON", waarde)
        if token in gezien:
            return gezien[token], waarde
        gezien[token] = waarde
    pytest.fail("geen botsing gevonden; is het token langer geworden?")


def test_botsing_geeft_elk_een_eigen_token(
    temp_vault: Vault, botsend_paar: tuple[str, str]
) -> None:
    eerste, tweede = botsend_paar
    token_1 = temp_vault.assign("v", "PERSON", eerste)
    token_2 = temp_vault.assign("v", "PERSON", tweede)

    assert token_1 != token_2
    assert len(token_1) == len("PERSON_") + TOKEN_LENGTH_HEX
    assert TOKEN_PATTERN.fullmatch(f"<{token_2}>"), "restore moet het langere token herkennen"
    hersteld = restore_text(f"<{token_1}> en <{token_2}>", "v", temp_vault)
    assert eerste in str(hersteld) and tweede in str(hersteld)

    # Ook bij een volgend verzoek, en in omgekeerde volgorde, blijft het token gelijk.
    assert temp_vault.assign("v", "PERSON", tweede) == token_2
    assert temp_vault.assign("v", "PERSON", eerste) == token_1


def test_zonder_botsing_verandert_het_token_niet(temp_vault: Vault) -> None:
    """Bestaande kluizen houden hun tokens: de korte vorm blijft de eerste keus."""
    token = temp_vault.make_token("v", "PERSON", "Anna Zwiersen")
    temp_vault.store("v", token, "PERSON", "Anna Zwiersen")
    assert temp_vault.assign("v", "PERSON", "Anna Zwiersen") == token
    assert re.fullmatch(r"PERSON_[0-9a-f]{6}", token)


def test_geen_vrij_token_is_een_harde_fout(
    temp_vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vault_module.Vault, "make_token", lambda *a, **k: "PERSON_aaaaaa")
    temp_vault.assign("v", "PERSON", "Anna")
    with pytest.raises(RuntimeError):
        temp_vault.assign("v", "PERSON", "Femke")
    assert temp_vault.lookup("v", "PERSON_aaaaaa") == "Anna"


def test_gelijktijdige_verzoeken_uit_meer_processen(temp_vault: Vault) -> None:
    """Twee workers delen het bestand maar niet het slot in het geheugen."""
    kluizen = [temp_vault, Vault(VaultConfig.from_env())]
    with ThreadPoolExecutor(8) as pool:
        tokens = list(pool.map(
            lambda i: kluizen[i % 2].assign("v", "PERSON", f"Naam {i // 4}"), range(200)
        ))
    assert len(set(tokens)) == 50
    for i, token in enumerate(tokens):
        assert temp_vault.lookup("v", token) == f"Naam {i // 4}"
