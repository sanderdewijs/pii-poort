"""
Layer A — Presidio + the service's Dutch recognizers.

Roept ``analyze_text`` aan, niet ``analyzer.analyze``: dat is het enige punt
waar het redactiepad de analyzer bereikt (zie ``app/analyzer.py``), en het
voegt drie herscans toe die de kale ``analyze`` overslaat — de hoofdletter-
herscan, de achternaam-uitbreiding en de querystring-herscan.

Dit onderscheid is niet academisch. Tot 17-08-2026 riep deze laag de kale
``analyze`` aan, waardoor het vangnet zwakker oordeelde dan de redactor die
het controleert: een naam als ``DE HEER VAN BERKHOUT`` wordt door de
productiedienst wél geredigeerd (regressietest in ``tests/test_caps_rescan.py``)
maar werd hier gemist. Gevolg was dat echte missers de bevestiging door een
tweede laag niet haalden en wegzakten in de eenlaags-ruis.

Een residual hier betekent "de dienst zou dit ook gemarkeerd hebben, was de
oorspronkelijke tekst er nog geweest" — het zuiverste ijkpunt voor gemiste
redacties. Die belofte klopt alleen als beide kanten dezelfde lagen zien.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.analyzer import analyze_text, filter_entities, get_analyzer, score_threshold

SNIPPET_RADIUS = 30

LayerFn = Callable[[str, dict[str, Any]], list[dict[str, Any]]]


def create_presidio_layer() -> LayerFn:
    """Factory: build a layer callable that reuses the service analyzer."""
    analyzer = get_analyzer()
    entities = filter_entities(analyzer, None, None)

    def analyze_layer(
        masked_text: str, record: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if not masked_text:
            return []
        threshold = score_threshold()
        results = analyze_text(analyzer, masked_text, entities, threshold)
        request_id = record.get("request_id")
        findings: list[dict[str, Any]] = []
        # De herscans leveren hun vondsten ongefilterd aan; in het redactiepad
        # ruimt select_spans dubbelingen op. Dat draait hier niet, dus houden
        # we per (start, end, type) de hoogste score en laten de rest vallen —
        # anders telt één plek dubbel in de residual-telling.
        best: dict[tuple[int, int, str], float] = {}
        for result in results:
            if result.score < threshold:
                continue
            key = (int(result.start), int(result.end), str(result.entity_type))
            if float(result.score) > best.get(key, -1.0):
                best[key] = float(result.score)
        for (start, end, entity_type), score in sorted(best.items()):
            findings.append(
                {
                    "request_id": request_id,
                    "layer": "presidio",
                    "type": entity_type,
                    "start": start,
                    "end": end,
                    "snippet": snippet(masked_text, start, end),
                    "score": score,
                }
            )
        return findings

    return analyze_layer


def snippet(
    text: str, start: int, end: int, *, radius: int = SNIPPET_RADIUS
) -> str:
    """Return ``text[start:end]`` with ``radius`` chars of context on each side."""
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    return text[lo:hi]
