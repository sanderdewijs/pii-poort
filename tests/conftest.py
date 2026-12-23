"""
Shared pytest fixtures. The slow ones (spaCy model load) are scoped to
``session`` so the whole suite shares a single Analyzer instance.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.vault import Vault, VaultConfig


@pytest.fixture
def temp_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Vault]:
    db_path = tmp_path / "vault.db"
    master_key = base64.b64encode(b"x" * 32).decode()
    monkeypatch.setenv("PII_MASTER_KEY", master_key)
    monkeypatch.setenv("VAULT_DB_PATH", str(db_path))
    monkeypatch.setenv("PII_TOKEN", "test-token-123")
    yield Vault(VaultConfig.from_env())


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"X-PII-Token": os.environ.get("PII_TOKEN", "test-token-123")}


@pytest.fixture(autouse=True)
def _leeg_uitrolregister(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Houd de suite los van een lokaal uitrolregister.

    ``shadowlab/deploys.jsonl`` is operationeel materiaal: er komen regels bij en
    ``vps`` gaat van ``false`` naar ``true`` zodra iets werkelijk is uitgerold.
    Zonder deze fixture zou een test die vandaag slaagt omvallen op het moment
    van een uitrol — een landmijn met een lange lont, en precies de stille
    koppeling die deze repo niet wil.

    Tests die het register wél willen zien, geven het pad expliciet mee;
    ``tests/shadowlab/test_deploys.py`` leest ``EXAMPLE_DEPLOYS_PATH``
    rechtstreeks en merkt hier dus niets van.
    """
    monkeypatch.setenv(
        "SHADOWLAB_DEPLOYS_PATH",
        str(tmp_path_factory.mktemp("geen-register") / "deploys.jsonl"),
    )
