"""
Batch analysis: token masking, pluggable detection layers, canary matching.

Layers A (Presidio), B (GLiNER), and C (Ollama dual-pass) are registered.
Default analyze stays A-only (dependency-light); enable B/C with
``--layers presidio,gliner,ollama``.
"""

from __future__ import annotations

from shadowlab.analyze.pipeline import (
    AVAILABLE_LAYERS,
    analyze_batch,
    analyze_batches,
    load_manifest_index,
    mask_tokens,
    resolve_layers,
)

__all__ = [
    "AVAILABLE_LAYERS",
    "analyze_batch",
    "analyze_batches",
    "load_manifest_index",
    "mask_tokens",
    "resolve_layers",
]
