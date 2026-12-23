"""
Shadow-log export: decrypt on the VPS, ship JSONL batches to the analyzer.

Runs where ``PII_MASTER_KEY`` already lives — the key never travels. Each
run picks up where the previous one stopped via a cursor file
(``cursor.json``: last exported timestamp + request_id), writes one batch
file, and only then advances the cursor. Batch files are written to a
``.part`` name and renamed when complete, so a transfer job (rsync) can
never see a half-written batch.

Why filters exist
-----------------
The batch contains **redacted text only**, but a missed name is by
definition still in it. Exporting every shadow-log row would force a
synthetic canary campaign to ship real client text to the analysis Mac.
Filtering (``vault_id`` / ``source``) makes "synthetic only" the easy
default stream; shipping real text remains a deliberate unfiltered run.

An unfiltered export keeps today's layout (``export_dir`` root + root
``cursor.json``) for backward compatibility with existing transfer jobs.
A filtered export writes to a deterministic subdirectory of ``export_dir``
(own cursor + batches) so filter streams never cannibalize each other and
rsync can target the synthetic subdir alone.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.vault import Vault

CURSOR_FILENAME = "cursor.json"

_SLUG_SAFE = re.compile(r"[^a-z0-9_-]+")


def filter_stream_slug(
    vault_id: str | None = None,
    source: str | None = None,
) -> str | None:
    """Deterministic export subdirectory for a filter stream, or None if unfiltered.

    Examples: ``vault-shadowlab``, ``source-shadowlab-canary``,
    ``vault-shadowlab_source-shadowlab-canary``. Values are lowercased and
    non-``[a-z0-9-_]`` characters become ``-``.
    """
    if vault_id is None and source is None:
        return None
    parts: list[str] = []
    if vault_id is not None:
        parts.append(f"vault-{_slug_part(vault_id)}")
    if source is not None:
        parts.append(f"source-{_slug_part(source)}")
    return "_".join(parts)


def _slug_part(value: str) -> str:
    cleaned = _SLUG_SAFE.sub("-", value.lower()).strip("-")
    return cleaned or "x"


def unique_batch_path(export_dir: Path, moment: datetime) -> Path:
    """Batchpad dat een bestaande batch nooit overschrijft.

    De naam draagt secondeprecisie, dus twee runs binnen dezelfde seconde
    zouden anders op hetzelfde pad uitkomen en zou de ``.part``-hernoeming de
    eerste batch stilzwijgend wissen. Dat is in de praktijk zeldzaam (één run
    per nacht per stroom) maar het verlies is onzichtbaar, en de analyse-inbox
    pikt ``shadow-batch-*-2.jsonl`` gewoon mee.
    """
    base = f"shadow-batch-{moment:%Y%m%dT%H%M%SZ}"
    candidate = export_dir / f"{base}.jsonl"
    attempt = 2
    while candidate.exists():
        candidate = export_dir / f"{base}-{attempt}.jsonl"
        attempt += 1
    return candidate


@dataclass(frozen=True)
class ExportResult:
    path: Path | None
    exported: int
    undecryptable: int


class ShadowExporter:
    """Export shadow-log rows since the stream cursor into one JSONL batch.

    Which rows end up in the batch depends on the constructor filters:

    * no filters — every shadow-log row (real client traffic + canaries);
      writes under ``export_dir`` itself;
    * ``vault_id`` and/or ``source`` — only matching rows; writes under
      ``export_dir/<filter-slug>/`` with a private cursor so streams stay
      independent.

    Filters are applied in SQL via :meth:`Vault.fetch_shadow_since` so
    non-matching ciphertext is never decrypted into process memory.
    """

    def __init__(
        self,
        vault: Vault,
        export_dir: Path,
        page_size: int = 500,
        *,
        vault_id: str | None = None,
        source: str | None = None,
    ) -> None:
        self._vault = vault
        self._page_size = page_size
        self._vault_id = vault_id
        self._source = source
        slug = filter_stream_slug(vault_id, source)
        self._export_dir = export_dir / slug if slug is not None else export_dir

    @property
    def export_dir(self) -> Path:
        """Directory that holds this stream's cursor and batch files."""
        return self._export_dir

    @property
    def _cursor_path(self) -> Path:
        return self._export_dir / CURSOR_FILENAME

    def _load_cursor(self) -> tuple[str | None, str]:
        if not self._cursor_path.exists():
            return None, ""
        cursor = json.loads(self._cursor_path.read_text(encoding="utf-8"))
        return cursor["timestamp"], cursor["request_id"]

    def _save_cursor(self, timestamp: str, request_id: str) -> None:
        self._cursor_path.write_text(
            json.dumps({"timestamp": timestamp, "request_id": request_id}),
            encoding="utf-8",
        )

    def run(self) -> ExportResult:
        """Export everything since the cursor into one new batch file.

        The cursor advances past undecryptable rows too (they are gone for
        good — retrying cannot fix a wrong key), but they are counted so the
        caller can alert: more than an incidental few means key trouble.
        """
        self._export_dir.mkdir(parents=True, exist_ok=True)
        after_ts, after_id = self._load_cursor()

        exported = 0
        undecryptable = 0
        last_row: tuple[str, str] | None = None
        batch_path = unique_batch_path(self._export_dir, datetime.now(UTC))
        part_path = batch_path.with_suffix(".jsonl.part")

        with part_path.open("w", encoding="utf-8") as fh:
            while True:
                entries = self._vault.fetch_shadow_since(
                    after_timestamp=after_ts,
                    after_request_id=after_id,
                    limit=self._page_size,
                    vault_id=self._vault_id,
                    source=self._source,
                )
                if not entries:
                    break
                for entry in entries:
                    last_row = (str(entry["timestamp"]), str(entry["request_id"]))
                    if entry["redacted_text"] is None:
                        undecryptable += 1
                        continue
                    fh.write(
                        json.dumps(
                            {
                                "request_id": entry["request_id"],
                                "vault_id": entry["vault_id"],
                                "source": entry["source"],
                                "timestamp": entry["timestamp"],
                                "spans": json.loads(str(entry["span_metadata"])),
                                "redacted_text": entry["redacted_text"],
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    exported += 1
                after_ts, after_id = last_row  # type: ignore[assignment]
                if len(entries) < self._page_size:
                    break

        if exported:
            part_path.rename(batch_path)
        else:
            part_path.unlink()
            batch_path = None  # type: ignore[assignment]
        if last_row is not None:
            self._save_cursor(*last_row)

        return ExportResult(
            path=batch_path if exported else None,
            exported=exported,
            undecryptable=undecryptable,
        )
