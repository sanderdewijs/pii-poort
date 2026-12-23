"""
Audit logging: counts only, never the original text or tokens. This is
enough to demonstrate redaction is happening (AVG/GDPR documentation)
without itself becoming a PII surface.

The optional *shadow log* (``SHADOW_LOG_ENABLED``) is a deliberate
exception, for shake-down periods where you need to measure how watertight
the redactor actually is. Counts prove what was caught; only the redacted
output can show what was *missed*. It is off by default, and the text it
stores is encrypted with the vault key — see ``Vault.log_shadow``.
"""

from __future__ import annotations

import json
import os
from collections import Counter

from app.pseudonymizer import PseudonymizedSpan
from app.vault import Vault


def shadow_log_enabled() -> bool:
    return os.environ.get("SHADOW_LOG_ENABLED", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def shadow_retention_days() -> int:
    try:
        return int(os.environ.get("SHADOW_RETENTION_DAYS", "30"))
    except ValueError:
        return 30


def log_pseudonymize(
    vault: Vault,
    request_id: str,
    vault_id: str,
    source: str | None,
    spans: list[PseudonymizedSpan],
) -> None:
    counts = Counter(s.type for s in spans)
    vault.log_audit(
        request_id=request_id,
        vault_id=vault_id,
        source=source,
        entity_counts=json.dumps(dict(counts), sort_keys=True),
    )


def log_shadow(
    vault: Vault,
    request_id: str,
    vault_id: str,
    source: str | None,
    spans: list[PseudonymizedSpan],
    redacted_text: str,
) -> None:
    """Record the redacted output plus per-span layer attribution, so a
    reviewer can spot leftover PII and see which layer caught what."""
    if not shadow_log_enabled():
        return

    metadata = [
        {
            "start": s.start,
            "end": s.end,
            "type": s.type,
            "layer": s.layer,
            "score": round(s.score, 4),
            "recognizer": s.recognizer,
        }
        for s in spans
    ]
    vault.log_shadow(
        request_id=request_id,
        vault_id=vault_id,
        source=source,
        span_metadata=json.dumps(metadata),
        redacted_text=redacted_text,
    )
