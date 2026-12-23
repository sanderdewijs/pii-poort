"""Residuals rangschikken op overeenstemming tussen lagen.

Aanleiding: een run leverde een lange lijst residuals waarvan er precies één een echt lek
was — een achternaam in kapitalen die de redactor liet staan.
Dat lek was óók de enige plek waar twee verschillende modelfamilies dezelfde
span én hetzelfde type zagen. De overige waren losse vondsten van één laag:
familierelaties ("moeder", "partner"), ziektenamen ("ME") en het wóórd
"telefonisch". Zonder ordening is zo'n lijst bij 300 records onwerkbaar.
"""

from __future__ import annotations

from typing import Any

from shadowlab.report import cluster_residuals, render_markdown


def finding(request_id: str, layer: str, type_: str, start: int, end: int, score: float,
            snippet: str = "fragment") -> dict[str, Any]:
    return {
        "request_id": request_id, "layer": layer, "type": type_,
        "start": start, "end": end, "score": score, "snippet": snippet, "canary": False,
    }


# Een echt lek, met verzonnen inhoud: gliner en ollama, zelfde span, zelfde type.
REAL_LEAK = [
    finding("req_lek", "gliner", "PERSON", 10, 24, 0.70, "MEVROUW JANSEN"),
    finding("req_lek", "ollama", "PERSON", 10, 24, 0.00, "MEVROUW JANSEN"),
]
# Twee lagen, overlappende span, maar oneens over het type — bleek geen lek.
TYPE_DISPUTE = [
    finding("req_artrose", "presidio", "DATE_TIME", 10, 25, 0.85, "Artrose stadium"),
    finding("req_artrose", "gliner", "LOCATION", 10, 25, 0.87, "Artrose stadium"),
]
# Klassieke eenlaags-ruis.
NOISE = [
    finding("req_moeder", "gliner", "PERSON", 0, 12, 0.99, "Mijn moeder heeft"),
    finding("req_tel", "gliner", "NL_PHONE", 5, 16, 0.62, "telefonisch bespreken"),
]


class TestClustering:
    def test_same_span_and_type_across_layers_ranks_first(self) -> None:
        clusters = cluster_residuals([*NOISE, *TYPE_DISPUTE, *REAL_LEAK])

        assert clusters[0]["request_id"] == "req_lek"
        assert clusters[0]["layers"] == ["gliner", "ollama"]
        assert clusters[0]["shared_types"] == ["PERSON"]

    def test_overlap_without_type_agreement_is_marked_as_such(self) -> None:
        [cluster] = cluster_residuals(TYPE_DISPUTE)

        assert len(cluster["layers"]) == 2
        assert cluster["shared_types"] == []
        assert cluster["types"] == ["DATE_TIME", "LOCATION"]

    def test_single_layer_findings_stay_single(self) -> None:
        clusters = cluster_residuals(NOISE)

        assert len(clusters) == 2
        assert all(len(c["layers"]) == 1 for c in clusters)

    def test_findings_in_different_requests_never_cluster(self) -> None:
        """Dezelfde offsets in een ander record zijn een andere plek."""
        clusters = cluster_residuals([
            finding("req_a", "gliner", "PERSON", 0, 10, 0.9),
            finding("req_b", "ollama", "PERSON", 0, 10, 0.9),
        ])

        assert len(clusters) == 2

    def test_canary_findings_are_not_residuals(self) -> None:
        canary = finding("req_c", "gliner", "PERSON", 0, 10, 0.9)
        canary["canary"] = True

        assert cluster_residuals([canary]) == []

    def test_touching_but_not_overlapping_spans_stay_apart(self) -> None:
        clusters = cluster_residuals([
            finding("req_x", "gliner", "PERSON", 0, 10, 0.9),
            finding("req_x", "ollama", "PERSON", 10, 20, 0.9),
        ])

        assert len(clusters) == 2

    def test_findings_without_offsets_do_not_break_clustering(self) -> None:
        bare = {"request_id": "req_y", "layer": "ollama", "type": "OTHER", "score": 0.0}

        clusters = cluster_residuals([*REAL_LEAK, bare])

        assert len(clusters) == 2
        assert clusters[0]["shared_types"] == ["PERSON"]


class TestReportSection:
    def _render(self, findings: list[dict[str, Any]]) -> str:
        summary = {
            "batch_id": "shadow-batch-20260806T141238Z",
            "entries": 60,
            "residual_count": len(findings),
            "layers": ["presidio", "gliner", "ollama"],
        }
        return render_markdown(summary, findings)

    def test_corroborated_section_lists_the_real_leak(self) -> None:
        markdown = self._render([*NOISE, *REAL_LEAK])

        assert "### 2a. Bevestigd door meerdere lagen" in markdown
        head = markdown.split("### 2b.")[0]
        assert "req_lek" in head
        assert "req_moeder" not in head

    def test_says_so_when_nothing_is_corroborated(self) -> None:
        markdown = self._render(NOISE)

        assert "Geen enkele plek werd door meer dan één laag gezien" in markdown

    def test_full_table_carries_the_agreement_column(self) -> None:
        markdown = self._render([*NOISE, *REAL_LEAK])

        assert "lagen op deze plek" in markdown
        assert "2 (zelfde type)" in markdown

    def test_single_layer_run_skips_the_split(self) -> None:
        """Met één laag zegt overeenstemming niets; dan geen extra kop."""
        summary = {
            "batch_id": "b", "entries": 1, "residual_count": 1, "layers": ["presidio"],
        }
        markdown = render_markdown(summary, [NOISE[0]])

        assert "### 2a." not in markdown
        assert "## 2. Residuals" in markdown
