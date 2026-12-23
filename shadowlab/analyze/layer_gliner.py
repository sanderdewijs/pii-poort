"""
Layer B — GLiNER-PII, used standalone (not via Presidio).

Shadowlab judges already-redacted text independently of the service pipeline.
Labels reuse the service mapping from ``app.recognizers.nl_gliner`` **plus**
``location`` → ``LOCATION``. The extra location label is intentional for the
vangnet: higher recall on street/city leaks matters more here than precision,
and hospital-name noise (e.g. UMCG) is acceptable in residual review.

Calibration constants (threshold default 0.6, denylist, entity mapping, model
name) are imported from ``nl_gliner`` — not duplicated. Shadowlab-specific
overrides use ``SHADOWLAB_GLINER_THRESHOLD`` / ``SHADOWLAB_GLINER_MODEL``.

Chunking, model load, offset remap, dedupe, and denylist live in
``app.gliner_scan`` so the service can reuse them for ``/v1/verify`` without
importing shadowlab (dependency direction: app ← shadowlab).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from app.gliner_scan import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    chunk_text,
    load_gliner_model,
    scan_text,
)
from app.recognizers.nl_gliner import (
    DEFAULT_GLINER_MODEL,
    DEFAULT_GLINER_THRESHOLD,
    GLINER_ENTITY_MAPPING,
)
from app.relation_filter import is_relation_suspicion
from shadowlab.analyze.layer_presidio import snippet

logger = logging.getLogger(__name__)

LayerFn = Callable[[str, dict[str, Any]], list[dict[str, Any]]]

# Service mapping + location for residual recall (see module docstring).
SHADOWLAB_GLINER_ENTITY_MAPPING: dict[str, str] = {
    **GLINER_ENTITY_MAPPING,
    "location": "LOCATION",
}

# Re-export for tests that still monkeypatch / import these names here.
_load_gliner_model = load_gliner_model


def shadowlab_gliner_threshold() -> float:
    """Read ``SHADOWLAB_GLINER_THRESHOLD``; invalid values fall back to 0.6."""
    raw = os.environ.get(
        "SHADOWLAB_GLINER_THRESHOLD", str(DEFAULT_GLINER_THRESHOLD)
    )
    try:
        return float(raw)
    except (TypeError, ValueError):
        return DEFAULT_GLINER_THRESHOLD


def shadowlab_gliner_model_name() -> str:
    raw = os.environ.get("SHADOWLAB_GLINER_MODEL", DEFAULT_GLINER_MODEL)
    return (raw or "").strip() or DEFAULT_GLINER_MODEL


def _relation_vocab() -> Any:
    """spaCy-vocab voor de relatiewoordmarkering, of ``None`` (dan geen markering).

    Dezelfde vocab als de redactor; de presidio-laag laadt die analyzer toch al.
    """
    try:
        from app.analyzer import get_analyzer

        return get_analyzer().nlp_engine.nlp["nl"].vocab
    except Exception:  # noqa: BLE001 - zonder vocab alleen niet markeren
        logger.warning("gliner-laag: geen spaCy-vocab; relation_only wordt niet gezet")
        return None


def create_gliner_layer() -> LayerFn:
    """Factory: load GLiNER once, return a layer callable for every record."""
    model_name = shadowlab_gliner_model_name()
    threshold = shadowlab_gliner_threshold()
    mapping = dict(SHADOWLAB_GLINER_ENTITY_MAPPING)
    # Loaded once per analyze run (per factory invocation), not per record.
    # Local name lookup so tests can monkeypatch ``_load_gliner_model``.
    model = _load_gliner_model(model_name)
    # R7 van docs/verify-relatiewoord-filter-ontwerp.md: het meetinstrument laat
    # niets vallen, maar markeert wat het filter op /v1/verify zou laten vallen.
    vocab = _relation_vocab()

    def analyze_layer(
        masked_text: str, record: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if not masked_text:
            return []

        request_id = record.get("request_id")
        raw = scan_text(
            masked_text,
            entity_mapping=mapping,
            threshold=threshold,
            model=model,
        )
        findings: list[dict[str, Any]] = []
        for f in raw:
            finding: dict[str, Any] = {
                "request_id": request_id,
                "layer": "gliner",
                "type": f.type,
                "start": f.start,
                "end": f.end,
                "snippet": snippet(masked_text, f.start, f.end),
                "score": f.score,
            }
            if is_relation_suspicion(masked_text, f.start, f.end, f.type, vocab):
                finding["relation_only"] = True
            findings.append(finding)
        return findings

    return analyze_layer


__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "SHADOWLAB_GLINER_ENTITY_MAPPING",
    "chunk_text",
    "create_gliner_layer",
    "shadowlab_gliner_model_name",
    "shadowlab_gliner_threshold",
]
