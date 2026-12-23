"""
Chunked GLiNER residual-PII scan — shared core for ``/v1/verify`` and shadowlab.

Rationale: a verification gate that rescans with the *same* engine that produced
the redaction is a tautology — deterministically it finds nothing new.
``/v1/verify`` therefore runs an *independent* detector (standalone GLiNER with
the calibrated service mapping), regardless of whether ``PII_GLINER_ENABLED``
is on for redaction. On the VPS the intended rollout is: redaction stays
spaCy+regex, verify adds the GLiNER second opinion.

This module owns model loading/caching, ~1000-char whitespace chunking with
100-char overlap, absolute offset remap, cross-chunk dedupe, and denylist
post-filter. Callers supply their own label→entity mapping (service: no
location; shadowlab layer B: with location).

``app`` must never import ``shadowlab``; dependency direction is app ← shadowlab.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from app.recognizers.nl_gliner import (
    DEFAULT_GLINER_MODEL,
    DEFAULT_GLINER_THRESHOLD,
    GLINER_ENTITY_MAPPING,
    MIN_SPAN_LENGTH,
    filter_denylist_results,
    gliner_model_name,
)

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 100

# Process-level model cache: model_name → loaded GLiNER instance.
_MODEL_CACHE: dict[str, Any] = {}


@dataclass(frozen=True)
class GlinerFinding:
    """One residual-PII suspicion (offsets into the scanned text)."""

    start: int
    end: int
    type: str
    score: float


def verify_threshold() -> float:
    """Read ``PII_VERIFY_THRESHOLD``; invalid/missing → GLiNER default 0.6."""
    raw = os.environ.get("PII_VERIFY_THRESHOLD", str(DEFAULT_GLINER_THRESHOLD))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return DEFAULT_GLINER_THRESHOLD


DEFAULT_VERIFY_RELATION_FILTER_ENABLED = False


def verify_relation_filter_enabled() -> bool:
    """``PII_VERIFY_RELATION_FILTER_ENABLED`` (default uit).

    Aan laat ``/v1/verify`` PERSON-vermoedens vallen die alleen uit een
    relatiewoord bestaan ("mijn man"). Zie ``app/relation_filter.py`` en
    ``docs/verify-relatiewoord-filter-ontwerp.md``. Uit is exact het oude gedrag.
    """
    raw = os.environ.get(
        "PII_VERIFY_RELATION_FILTER_ENABLED", str(DEFAULT_VERIFY_RELATION_FILTER_ENABLED)
    )
    return raw.strip().lower() in {"1", "true", "yes"}


def gliner_importable() -> bool:
    """True when the optional ``gliner`` package can be imported."""
    try:
        import gliner  # noqa: F401
    except ImportError:
        return False
    return True


def load_gliner_model(model_name: str) -> Any:
    """Import gliner lazily and load the pretrained model.

    Raises ``RuntimeError`` with a Dutch install hint when the package is
    missing. First-ever load downloads ~600 MB into the HF cache.
    """
    try:
        from gliner import GLiNER
    except ImportError as exc:
        raise RuntimeError(
            "Het gliner-pakket ontbreekt. Installeer met: "
            "pip install -r requirements-gliner.txt"
        ) from exc
    return GLiNER.from_pretrained(model_name)


def get_cached_model(model_name: str | None = None) -> Any:
    """Lazy per-process cache of the GLiNER model (keyed by name)."""
    name = (model_name or gliner_model_name()).strip() or DEFAULT_GLINER_MODEL
    cached = _MODEL_CACHE.get(name)
    if cached is not None:
        return cached
    model = load_gliner_model(name)
    _MODEL_CACHE[name] = model
    return model


def clear_model_cache() -> None:
    """Drop cached models (tests)."""
    _MODEL_CACHE.clear()


def chunk_text(
    text: str,
    *,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[tuple[int, str]]:
    """Split ``text`` into overlapping chunks on whitespace when possible.

    Returns ``(absolute_start, chunk_text)`` pairs. Offsets of entities found
    inside a chunk are ``absolute_start + local_start``.
    """
    n = len(text)
    if n == 0:
        return []
    if n <= chunk_size:
        return [(0, text)]

    chunks: list[tuple[int, str]] = []
    start = 0
    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            # Prefer a whitespace break looking back from the hard limit.
            break_at = _rfind_whitespace(text, start, end)
            if break_at is not None and break_at > start:
                end = break_at + 1  # include the whitespace separator

        if end <= start:
            # Pathological: no progress (e.g. no whitespace in a huge token).
            end = min(start + chunk_size, n)

        chunks.append((start, text[start:end]))
        if end >= n:
            break

        next_start = end - overlap
        if next_start <= start:
            next_start = end
        # Snap next_start forward onto a whitespace boundary when mid-word.
        next_start = _snap_start_to_whitespace(text, next_start, end)
        if next_start <= start:
            next_start = end
        start = next_start

    return chunks


def _rfind_whitespace(text: str, start: int, end: int) -> int | None:
    """Index of the last whitespace in ``text[start:end]``, or None."""
    i = end - 1
    while i > start:
        if text[i].isspace():
            return i
        i -= 1
    return None


def _snap_start_to_whitespace(text: str, candidate: int, limit: int) -> int:
    """If ``candidate`` splits a word, move forward to after the next space."""
    n = len(text)
    if candidate <= 0 or candidate >= n:
        return candidate
    # Already on a boundary.
    if text[candidate].isspace() or text[candidate - 1].isspace():
        while candidate < n and text[candidate].isspace():
            candidate += 1
        return candidate
    j = candidate
    while j < min(limit, n) and not text[j].isspace():
        j += 1
    if j < n and text[j].isspace():
        j += 1
        while j < n and text[j].isspace():
            j += 1
        return j
    return candidate


def _dedupe_key(entity_type: str, start: int, end: int) -> tuple[str, int, int]:
    return (entity_type, start, end)


def scan_text(
    text: str,
    *,
    entity_mapping: Mapping[str, str] | None = None,
    threshold: float | None = None,
    model: Any | None = None,
    model_name: str | None = None,
) -> list[GlinerFinding]:
    """Run a chunked GLiNER scan; return findings at/above threshold.

    Parameters
    ----------
    text:
        Text to scan (callers should mask pseudonymization tokens first).
    entity_mapping:
        GLiNER label → service entity type. Defaults to the calibrated
        service mapping (**without** ``location``).
    threshold:
        Minimum score; defaults to ``DEFAULT_GLINER_THRESHOLD`` (0.6).
    model:
        Preloaded GLiNER instance. When omitted, loads via
        ``get_cached_model(model_name)``.
    model_name:
        HF model id when ``model`` is not supplied.
    """
    if not text:
        return []

    mapping = dict(entity_mapping) if entity_mapping is not None else dict(
        GLINER_ENTITY_MAPPING
    )
    labels = list(mapping.keys())
    if not labels:
        return []

    thr = DEFAULT_GLINER_THRESHOLD if threshold is None else float(threshold)
    gliner = model if model is not None else get_cached_model(model_name)

    findings: list[GlinerFinding] = []
    seen: set[tuple[str, int, int]] = set()

    for abs_start, chunk in chunk_text(text):
        predictions = gliner.predict_entities(
            text=chunk,
            labels=labels,
            threshold=thr,
        )
        for pred in predictions:
            local_start = int(pred["start"])
            local_end = int(pred["end"])
            full_start = abs_start + local_start
            full_end = abs_start + local_end
            label = str(pred.get("label", ""))
            entity_type = mapping.get(
                label, label.upper() if label else "UNKNOWN"
            )
            score = float(pred.get("score", 0.0))

            # Same denylist post-filter as the service recognizer.
            probe = SimpleNamespace(start=full_start, end=full_end)
            kept = filter_denylist_results(
                [probe],  # type: ignore[list-item]
                text,
                min_length=MIN_SPAN_LENGTH,
            )
            if not kept:
                continue

            key = _dedupe_key(entity_type, full_start, full_end)
            if key in seen:
                continue
            seen.add(key)

            findings.append(
                GlinerFinding(
                    start=full_start,
                    end=full_end,
                    type=entity_type,
                    score=score,
                )
            )

    return findings
