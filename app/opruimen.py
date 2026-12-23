"""Ruim verlopen gegevens op: ``python -m app.opruimen``.

De service ruimt niet uit zichzelf op. Plan dit commando dagelijks in, anders
hebben ``VAULT_RETENTION_DAYS`` en ``SHADOW_RETENTION_DAYS`` geen effect.
Een ongeldige waarde is een fout en geen stille terugval: "nooit opruimen" mag
alleen als iemand ``0`` heeft ingevuld.
"""

from __future__ import annotations

import os
import sys

from app.vault import Vault, VaultConfig

DEFAULT_VAULT_RETENTION_DAYS = 90
DEFAULT_SHADOW_RETENTION_DAYS = 30


def _dagen(naam: str, default: int) -> int:
    raw = os.environ.get(naam, "").strip() or str(default)
    if not raw.isdigit():
        raise ValueError(f"{naam} moet een geheel getal van 0 of hoger zijn, niet {raw!r}")
    return int(raw)


def main() -> int:
    try:
        vault_dagen = _dagen("VAULT_RETENTION_DAYS", DEFAULT_VAULT_RETENTION_DAYS)
        shadow_dagen = _dagen("SHADOW_RETENTION_DAYS", DEFAULT_SHADOW_RETENTION_DAYS)
        vault = Vault(VaultConfig.from_env())
    except (RuntimeError, ValueError) as exc:
        print(f"opruimen mislukt: {exc}", file=sys.stderr)
        return 2
    mappings = vault.cleanup_expired(vault_dagen)
    shadow = vault.cleanup_expired_shadow(shadow_dagen)
    print(f"mappings: {mappings} verwijderd (bewaartermijn {vault_dagen} dagen, 0 = nooit)")
    print(f"shadow log: {shadow} verwijderd (bewaartermijn {shadow_dagen} dagen, 0 = nooit)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
