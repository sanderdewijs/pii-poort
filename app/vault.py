"""
Reversible pseudonym vault.

Per ``vault_id`` derives a unique 32-byte key via HKDF from the
master key, then uses that key for both:
- Fernet symmetric encryption of the original PII value
- HMAC-SHA256 to derive a deterministic short token (so the same
  value within the same vault always yields the same token,
  giving downstream LLMs a coherent picture)

Storage is a single SQLite file. WAL mode is enabled for safe
concurrent reads while the FastAPI workers write.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# 6 hex chars = 24 bits. Per vault and entity type a collision becomes likely
# (50%) around 4,800 distinct values, so it does happen in large vaults.
# ``Vault.assign`` then lengthens the token of the later value; without that,
# restoring would silently return somebody else's name. 16 is the longest form
# ``TOKEN_PATTERN`` in ``pseudonymizer.py`` accepts.
TOKEN_LENGTH_HEX = 6
TOKEN_LENGTH_MAX = 16
HKDF_INFO = b"pii-vault-v1"


@dataclass(frozen=True)
class VaultConfig:
    db_path: Path
    master_key: bytes  # 32 raw bytes

    @classmethod
    def from_env(cls) -> VaultConfig:
        db_path_str = os.environ.get("VAULT_DB_PATH", "/data/vault.db")
        master_key_b64 = os.environ.get("PII_MASTER_KEY", "")
        if not master_key_b64:
            raise RuntimeError("PII_MASTER_KEY is not configured.")
        master_key = base64.b64decode(master_key_b64)
        if len(master_key) != 32:
            raise RuntimeError(
                f"PII_MASTER_KEY must decode to 32 bytes, got {len(master_key)}."
            )
        return cls(db_path=Path(db_path_str), master_key=master_key)


class Vault:
    def __init__(self, config: VaultConfig) -> None:
        self._config = config
        self._lock = threading.Lock()
        self._config.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mappings (
                    vault_id TEXT NOT NULL,
                    token TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    encrypted_value BLOB NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    last_seen_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    occurrence_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (vault_id, token)
                );
                CREATE INDEX IF NOT EXISTS idx_mappings_cleanup
                    ON mappings (last_seen_at);

                CREATE TABLE IF NOT EXISTS audit_log (
                    request_id TEXT PRIMARY KEY,
                    vault_id TEXT NOT NULL,
                    source TEXT,
                    timestamp TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    entity_counts TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shadow_log (
                    request_id TEXT PRIMARY KEY,
                    vault_id TEXT NOT NULL,
                    source TEXT,
                    timestamp TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    span_metadata TEXT NOT NULL,
                    encrypted_redacted_text BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_shadow_cleanup
                    ON shadow_log (timestamp);
                """
            )

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self._config.db_path, isolation_level=None, timeout=10)
        try:
            yield conn
        finally:
            conn.close()

    def _vault_key(self, vault_id: str) -> bytes:
        """Derive a per-vault 32-byte key from the master key + vault_id."""
        return HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=vault_id.encode("utf-8"),
            info=HKDF_INFO,
        ).derive(self._config.master_key)

    def _fernet(self, vault_key: bytes) -> Fernet:
        # Fernet expects a 32-byte url-safe base64 key
        return Fernet(base64.urlsafe_b64encode(vault_key))

    def make_token(
        self, vault_id: str, entity_type: str, value: str, length: int = TOKEN_LENGTH_HEX
    ) -> str:
        """
        Deterministic token for (vault, type, value). Returns the bare token
        body (e.g. ``PERSON_a4f2c1``) without the surrounding ``< >`` —
        callers wrap it as needed.
        """
        vault_key = self._vault_key(vault_id)
        digest = hmac.new(
            vault_key,
            f"{entity_type}:{value}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return f"{entity_type}_{digest[:length]}"

    def assign(self, vault_id: str, entity_type: str, value: str) -> str:
        """Store the mapping and return its token, never one that belongs to another value.

        On a collision the later value gets a longer prefix of its own digest,
        so it keeps the same token on every following request. Check and insert
        share one write transaction, because several workers use the same file.
        """
        fernet = self._fernet(self._vault_key(vault_id))
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for length in range(TOKEN_LENGTH_HEX, TOKEN_LENGTH_MAX + 1, 2):
                    token = self.make_token(vault_id, entity_type, value, length)
                    row = conn.execute(
                        "SELECT encrypted_value FROM mappings WHERE vault_id = ? AND token = ?",
                        (vault_id, token),
                    ).fetchone()
                    if row is None:
                        conn.execute(
                            "INSERT INTO mappings (vault_id, token, entity_type, encrypted_value)"
                            " VALUES (?, ?, ?, ?)",
                            (vault_id, token, entity_type, fernet.encrypt(value.encode("utf-8"))),
                        )
                    elif self._decrypts_to(fernet, row[0], value):
                        conn.execute(
                            "UPDATE mappings SET last_seen_at = CURRENT_TIMESTAMP,"
                            " occurrence_count = occurrence_count + 1"
                            " WHERE vault_id = ? AND token = ?",
                            (vault_id, token),
                        )
                    else:
                        continue
                    conn.execute("COMMIT")
                    return token
                raise RuntimeError("no free token for this value; refusing to reuse one")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _decrypts_to(fernet: Fernet, encrypted: bytes, value: str) -> bool:
        try:
            return fernet.decrypt(encrypted).decode("utf-8") == value
        except InvalidToken:
            return False

    def store(self, vault_id: str, token: str, entity_type: str, value: str) -> None:
        """
        Insert or update a mapping. Idempotent: re-storing the same
        (vault, token) increments occurrence_count and bumps last_seen_at.
        """
        vault_key = self._vault_key(vault_id)
        encrypted = self._fernet(vault_key).encrypt(value.encode("utf-8"))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mappings (vault_id, token, entity_type, encrypted_value)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (vault_id, token) DO UPDATE SET
                    last_seen_at = CURRENT_TIMESTAMP,
                    occurrence_count = mappings.occurrence_count + 1
                """,
                (vault_id, token, entity_type, encrypted),
            )

    def lookup(self, vault_id: str, token: str) -> str | None:
        """Return the original value for (vault, token), or None if unknown."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT encrypted_value FROM mappings WHERE vault_id = ? AND token = ?",
                (vault_id, token),
            ).fetchone()
        if row is None:
            return None
        vault_key = self._vault_key(vault_id)
        try:
            return self._fernet(vault_key).decrypt(row[0]).decode("utf-8")
        except InvalidToken:
            return None

    def log_audit(
        self,
        request_id: str,
        vault_id: str,
        source: str | None,
        entity_counts: str,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO audit_log (request_id, vault_id, source, entity_counts)
                VALUES (?, ?, ?, ?)
                """,
                (request_id, vault_id, source, entity_counts),
            )

    def log_shadow(
        self,
        request_id: str,
        vault_id: str,
        source: str | None,
        span_metadata: str,
        redacted_text: str,
    ) -> None:
        """
        Record a redaction *result* for later leak review. The redacted text
        is encrypted with the vault key like any mapping: by definition it
        contains PII whenever a layer missed something, which is exactly
        what this log exists to surface.
        """
        encrypted = self._fernet(self._vault_key(vault_id)).encrypt(
            redacted_text.encode("utf-8")
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO shadow_log
                    (request_id, vault_id, source, span_metadata, encrypted_redacted_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (request_id, vault_id, source, span_metadata, encrypted),
            )

    def fetch_shadow(self, vault_id: str, limit: int = 100) -> list[dict[str, object]]:
        """Decrypt recent shadow entries for a vault, newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT request_id, source, timestamp, span_metadata, encrypted_redacted_text
                FROM shadow_log WHERE vault_id = ?
                ORDER BY timestamp DESC LIMIT ?
                """,
                (vault_id, limit),
            ).fetchall()

        fernet = self._fernet(self._vault_key(vault_id))
        entries: list[dict[str, object]] = []
        for request_id, source, timestamp, span_metadata, encrypted in rows:
            try:
                redacted_text = fernet.decrypt(encrypted).decode("utf-8")
            except InvalidToken:
                continue
            entries.append(
                {
                    "request_id": request_id,
                    "source": source,
                    "timestamp": timestamp,
                    "span_metadata": span_metadata,
                    "redacted_text": redacted_text,
                }
            )
        return entries

    def fetch_shadow_since(
        self,
        after_timestamp: str | None = None,
        after_request_id: str = "",
        limit: int = 500,
        *,
        vault_id: str | None = None,
        source: str | None = None,
    ) -> list[dict[str, object]]:
        """Page shadow entries across vaults, ordered by
        ``(timestamp, request_id)`` so a caller can resume from a cursor.

        Exists for the shadowlab exporter: ``fetch_shadow`` is per-vault,
        newest-first and cursorless, which cannot express "everything since
        the last export run". The request_id tie-break matters because
        ``CURRENT_TIMESTAMP`` has second granularity — bursts share one
        timestamp, and without the tie-break a cursor would skip or repeat
        rows inside such a burst.

        Optional ``vault_id`` / ``source`` filters are applied as extra AND
        clauses in SQL (parameterized). Filtering must happen in SQL, not
        in Python post-filtering: a post-filter would still decrypt non-
        matching rows (including real client text) into process memory,
        which defeats a canary-only export stream.

        Undecryptable rows are returned with ``redacted_text: None`` rather
        than silently dropped: the caller's cursor must still advance past
        them, and the caller decides whether to count or alert.
        """
        conditions: list[str] = []
        params: list[object] = []
        if after_timestamp is not None:
            # Parentheses keep the OR-cursor from mixing with AND filters.
            conditions.append(
                "(timestamp > ? OR (timestamp = ? AND request_id > ?))"
            )
            params.extend([after_timestamp, after_timestamp, after_request_id])
        if vault_id is not None:
            conditions.append("vault_id = ?")
            params.append(vault_id)
        if source is not None:
            conditions.append("source = ?")
            params.append(source)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT request_id, vault_id, source, timestamp,
                       span_metadata, encrypted_redacted_text
                FROM shadow_log {where}
                ORDER BY timestamp, request_id LIMIT ?
                """,  # noqa: S608 — `where` is built from fixed literals, params bound
                (*params, limit),
            ).fetchall()

        fernets: dict[str, Fernet] = {}
        entries: list[dict[str, object]] = []
        for request_id, vault_id, source, timestamp, span_metadata, encrypted in rows:
            fernet = fernets.get(vault_id)
            if fernet is None:
                fernet = fernets[vault_id] = self._fernet(self._vault_key(vault_id))
            try:
                redacted_text: str | None = fernet.decrypt(encrypted).decode("utf-8")
            except InvalidToken:
                redacted_text = None
            entries.append(
                {
                    "request_id": request_id,
                    "vault_id": vault_id,
                    "source": source,
                    "timestamp": timestamp,
                    "span_metadata": span_metadata,
                    "redacted_text": redacted_text,
                }
            )
        return entries

    def fetch_shadow_candidates(
        self,
        *,
        since: str | None = None,
        until: str | None = None,
        vault_id: str | None = None,
        source: str | None = None,
    ) -> list[tuple[str, str]]:
        """``(request_id, 'YYYY-MM-DD')`` voor rijen in het bereik — zonder decryptie.

        De trekking van een steekproef mag niet betekenen dat álle kandidaten
        eerst ontsleuteld worden; dan staat het hele bereik in procesgeheugen om
        er vervolgens een handvol uit te kiezen. Deze methode levert alleen de
        sleutels waarop geselecteerd wordt, zodat ``fetch_shadow_by_request_ids``
        daarna precies de gekozen rijen ontsleutelt.

        De bucket is een dag, geen maand. Het shadow-log is een tijdelijk
        meetinstrument: bij een bewaartermijn van 30 dagen bestaan er hooguit
        twee maandbuckets, dus stratificeren per maand levert vrijwel één hoop.
        Per dag telt hetzelfde venster dertig buckets, en dat is de
        korrel waarop de instroom ook echt varieert.

        ``since``/``until`` zijn ISO-datums (``YYYY-MM-DD``); ``until`` is
        exclusief, zodat dag- en maandgrenzen zonder tijdzone-gedoe aansluiten.
        """
        conditions: list[str] = []
        params: list[object] = []
        if since is not None:
            conditions.append("timestamp >= ?")
            params.append(since)
        if until is not None:
            conditions.append("timestamp < ?")
            params.append(until)
        if vault_id is not None:
            conditions.append("vault_id = ?")
            params.append(vault_id)
        if source is not None:
            conditions.append("source = ?")
            params.append(source)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT request_id, strftime('%Y-%m-%d', timestamp)
                FROM shadow_log {where}
                ORDER BY timestamp, request_id
                """,  # noqa: S608 — `where` is built from fixed literals, params bound
                tuple(params),
            ).fetchall()
        return [(str(request_id), str(day)) for request_id, day in rows]

    def fetch_shadow_by_request_ids(
        self, request_ids: list[str]
    ) -> list[dict[str, object]]:
        """Ontsleutel precies de opgegeven rijen, in ``(timestamp, request_id)``-orde.

        Tegenhanger van :meth:`fetch_shadow_candidates`. Onontsleutelbare rijen
        komen net als bij ``fetch_shadow_since`` terug met ``redacted_text:
        None`` in plaats van dat ze stilzwijgend verdwijnen.
        """
        if not request_ids:
            return []
        placeholders = ",".join("?" * len(request_ids))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT request_id, vault_id, source, timestamp,
                       span_metadata, encrypted_redacted_text
                FROM shadow_log WHERE request_id IN ({placeholders})
                ORDER BY timestamp, request_id
                """,  # noqa: S608 — placeholders are bound parameters
                tuple(request_ids),
            ).fetchall()

        fernets: dict[str, Fernet] = {}
        entries: list[dict[str, object]] = []
        for request_id, vault_id, source, timestamp, span_metadata, encrypted in rows:
            fernet = fernets.get(vault_id)
            if fernet is None:
                fernet = fernets[vault_id] = self._fernet(self._vault_key(vault_id))
            try:
                redacted_text: str | None = fernet.decrypt(encrypted).decode("utf-8")
            except InvalidToken:
                redacted_text = None
            entries.append(
                {
                    "request_id": request_id,
                    "vault_id": vault_id,
                    "source": source,
                    "timestamp": timestamp,
                    "span_metadata": span_metadata,
                    "redacted_text": redacted_text,
                }
            )
        return entries

    def cleanup_expired_shadow(self, retention_days: int) -> int:
        """Remove shadow entries older than retention_days. Returns rows deleted."""
        if retention_days <= 0:
            return 0
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM shadow_log WHERE timestamp < datetime('now', ?)",
                (f"-{int(retention_days)} days",),
            )
            return cur.rowcount or 0

    def cleanup_expired(self, retention_days: int) -> int:
        """Remove mappings with last_seen_at older than retention_days. Returns rows deleted."""
        if retention_days <= 0:
            return 0
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM mappings WHERE last_seen_at < datetime('now', ?)",
                (f"-{int(retention_days)} days",),
            )
            return cur.rowcount or 0

    def is_writable(self) -> bool:
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False
