"""
Golden-corpus loader and evaluator for the NL PII redactor.

Markers live inline in the corpus text:

  ``[[TYPE:value]]``     gated positive — must be redacted (lenient: any final span)
  ``[[TYPE?:value]]``    known-miss positive — record only, never fail
  ``[[!TYPE:value]]``    gated negative — must not be redacted as TYPE
  ``[[!*:value]]``       gated negative — must not be redacted at all
  ``[[!TYPE?:value]]`` / ``[[!*?:value]]``  known-issue negatives — record only

Evaluation uses the service's final span selection (analyzer + select_spans
with an empty manifest), so results match what `/v1/analyze` would return
without ``known_entities``.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.analyzer import analyze_text, filter_entities, get_analyzer
from app.pseudonymizer import Candidate, select_spans

MARKER_RE = re.compile(r"\[\[(!?)([A-Z_*]+)(\??):(.*?)\]\]", re.DOTALL)

CORPUS_PATH = Path(__file__).resolve().parent / "golden_nl.jsonl"
BASELINE_REPORT_PATH = Path(__file__).resolve().parent / "baseline_report.md"


@dataclass(frozen=True)
class Marker:
    """One annotated span after markers have been stripped from the text."""

    record_id: str
    tier: str
    field: str
    raw: str
    entity_type: str
    value: str
    start: int
    end: int
    is_negative: bool
    is_known_issue: bool

    @property
    def is_gated(self) -> bool:
        return not self.is_known_issue

    @property
    def is_positive(self) -> bool:
        return not self.is_negative

    @property
    def is_wildcard_negative(self) -> bool:
        return self.is_negative and self.entity_type == "*"


@dataclass(frozen=True)
class CorpusRecord:
    id: str
    tier: str
    field: str
    annotated_text: str
    stripped_text: str
    markers: list[Marker]


@dataclass(frozen=True)
class FinalSpan:
    start: int
    end: int
    entity_type: str
    score: float
    recognizer: str
    layer: str

    def overlaps(self, start: int, end: int) -> bool:
        return self.start < end and self.end > start

    def format(self, text: str) -> str:
        snippet = text[self.start : self.end]
        return (
            f"{self.entity_type}[{self.start}:{self.end}] "
            f"{snippet!r} score={self.score:.2f} recognizer={self.recognizer}"
        )


@dataclass
class MarkerOutcome:
    marker: Marker
    overlapping: list[FinalSpan]
    lenient_hit: bool
    strict_type_hit: bool
    """True when a same-type final span overlaps (positives) or when a
    forbidden type overlaps (negatives: TYPE match, or any type for ``*``)."""
    violated: bool
    """Gated failure: positive miss or negative leak."""


@dataclass
class EvalReport:
    records: list[CorpusRecord]
    spans_by_record: dict[str, list[FinalSpan]]
    outcomes: list[MarkerOutcome]

    @property
    def gated_positives(self) -> list[MarkerOutcome]:
        return [o for o in self.outcomes if o.marker.is_positive and o.marker.is_gated]

    @property
    def gated_negatives(self) -> list[MarkerOutcome]:
        return [o for o in self.outcomes if o.marker.is_negative and o.marker.is_gated]

    @property
    def known_issues(self) -> list[MarkerOutcome]:
        return [o for o in self.outcomes if o.marker.is_known_issue]

    @property
    def gated_positive_misses(self) -> list[MarkerOutcome]:
        return [o for o in self.gated_positives if o.violated]

    @property
    def gated_negative_violations(self) -> list[MarkerOutcome]:
        return [o for o in self.gated_negatives if o.violated]

    @property
    def known_issue_now_passing(self) -> list[MarkerOutcome]:
        """Known-issue markers whose outcome is unexpectedly 'good' today."""
        out: list[MarkerOutcome] = []
        for o in self.known_issues:
            if o.marker.is_positive and o.lenient_hit:
                out.append(o)
            elif o.marker.is_negative and not o.strict_type_hit:
                # no forbidden overlap → clean (candidate to promote to gated)
                out.append(o)
        return out


def load_corpus(path: Path | str | None = None) -> list[CorpusRecord]:
    """Parse JSONL, strip markers, compute absolute span offsets in stripped text."""
    corpus_path = Path(path) if path is not None else CORPUS_PATH
    records: list[CorpusRecord] = []
    with corpus_path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            try:
                record = _parse_record(data)
            except Exception as exc:  # pragma: no cover - defensive
                raise ValueError(
                    f"Failed to parse corpus record at line {line_no}: {exc}"
                ) from exc
            records.append(record)
    return records


def _parse_record(data: dict[str, Any]) -> CorpusRecord:
    record_id = data["id"]
    tier = data["tier"]
    field_name = data["field"]
    annotated = data["text"]
    stripped_parts: list[str] = []
    markers: list[Marker] = []
    pos = 0
    for match in MARKER_RE.finditer(annotated):
        stripped_parts.append(annotated[pos : match.start()])
        value = match.group(4)
        start = sum(len(part) for part in stripped_parts)
        stripped_parts.append(value)
        end = start + len(value)
        markers.append(
            Marker(
                record_id=record_id,
                tier=tier,
                field=field_name,
                raw=match.group(0),
                entity_type=match.group(2),
                value=value,
                start=start,
                end=end,
                is_negative=bool(match.group(1)),
                is_known_issue=bool(match.group(3)),
            )
        )
        pos = match.end()
    stripped_parts.append(annotated[pos:])
    stripped = "".join(stripped_parts)
    return CorpusRecord(
        id=record_id,
        tier=tier,
        field=field_name,
        annotated_text=annotated,
        stripped_text=stripped,
        markers=markers,
    )


def final_spans_for_text(text: str, analyzer: Any | None = None) -> list[FinalSpan]:
    """Run the service path: analyze → select_spans(empty manifest)."""
    engine = analyzer if analyzer is not None else get_analyzer()
    entities = filter_entities(engine, None, None)
    results = analyze_text(engine, text, entities)
    selected: list[Candidate] = select_spans(text, results, [])
    return [
        FinalSpan(
            start=c.start,
            end=c.end,
            entity_type=c.entity_type,
            score=c.score,
            recognizer=c.recognizer,
            layer=c.layer,
        )
        for c in selected
    ]


def _overlaps(marker: Marker, spans: list[FinalSpan]) -> list[FinalSpan]:
    return [s for s in spans if s.overlaps(marker.start, marker.end)]


def evaluate_marker(marker: Marker, spans: list[FinalSpan]) -> MarkerOutcome:
    overlapping = _overlaps(marker, spans)
    if marker.is_positive:
        lenient_hit = bool(overlapping)
        strict_type_hit = any(s.entity_type == marker.entity_type for s in overlapping)
        violated = marker.is_gated and not lenient_hit
        return MarkerOutcome(
            marker=marker,
            overlapping=overlapping,
            lenient_hit=lenient_hit,
            strict_type_hit=strict_type_hit,
            violated=violated,
        )

    # Negative: strict_type_hit means "forbidden type present" (or any for *).
    if marker.is_wildcard_negative:
        forbidden = overlapping
    else:
        forbidden = [s for s in overlapping if s.entity_type == marker.entity_type]
    strict_type_hit = bool(forbidden)
    violated = marker.is_gated and strict_type_hit
    return MarkerOutcome(
        marker=marker,
        overlapping=overlapping if marker.is_wildcard_negative else forbidden,
        lenient_hit=bool(overlapping),
        strict_type_hit=strict_type_hit,
        violated=violated,
    )


def evaluate_corpus(
    records: list[CorpusRecord] | None = None,
    analyzer: Any | None = None,
) -> EvalReport:
    engine = analyzer if analyzer is not None else get_analyzer()
    corpus = records if records is not None else load_corpus()
    spans_by_record: dict[str, list[FinalSpan]] = {}
    outcomes: list[MarkerOutcome] = []
    for record in corpus:
        spans = final_spans_for_text(record.stripped_text, analyzer=engine)
        spans_by_record[record.id] = spans
        for marker in record.markers:
            outcomes.append(evaluate_marker(marker, spans))
    return EvalReport(
        records=corpus,
        spans_by_record=spans_by_record,
        outcomes=outcomes,
    )


def format_positive_miss(outcome: MarkerOutcome, text: str) -> str:
    m = outcome.marker
    actual = (
        ", ".join(s.format(text) for s in outcome.overlapping)
        if outcome.overlapping
        else "(no overlapping final span)"
    )
    return (
        f"{m.record_id} gated positive miss: {m.raw} "
        f"(expected any redaction overlapping {m.value!r} "
        f"as ideally {m.entity_type}; actual: {actual})"
    )


def format_negative_violation(outcome: MarkerOutcome, text: str) -> str:
    m = outcome.marker
    expected = (
        "no redaction at all"
        if m.is_wildcard_negative
        else f"not redacted as {m.entity_type}"
    )
    actual = ", ".join(s.format(text) for s in outcome.overlapping) or "(none)"
    return (
        f"{m.record_id} gated negative leak: {m.raw} "
        f"(expected {expected}; actual: {actual})"
    )


def _per_type_recall(
    outcomes: list[MarkerOutcome],
) -> list[tuple[str, int, int, int, float, float]]:
    """Return rows: type, total, lenient_hits, strict_hits, lenient_recall, strict_recall."""
    by_type: dict[str, list[MarkerOutcome]] = defaultdict(list)
    for o in outcomes:
        if o.marker.is_positive and o.marker.is_gated:
            by_type[o.marker.entity_type].append(o)
    rows: list[tuple[str, int, int, int, float, float]] = []
    for etype in sorted(by_type):
        group = by_type[etype]
        total = len(group)
        lenient = sum(1 for o in group if o.lenient_hit)
        strict = sum(1 for o in group if o.strict_type_hit)
        rows.append(
            (
                etype,
                total,
                lenient,
                strict,
                lenient / total if total else 0.0,
                strict / total if total else 0.0,
            )
        )
    return rows


def render_baseline_report(report: EvalReport) -> str:
    """Markdown baseline report for version control."""
    lines: list[str] = [
        "# Golden corpus baseline report",
        "",
        "Generated by `tests/corpus/test_golden_corpus.py` from "
        "`tests/corpus/golden_nl.jsonl` against the current analyzer + "
        "`select_spans` (empty manifest).",
        "",
        f"- Records: **{len(report.records)}**",
        f"- Markers: **{len(report.outcomes)}**",
        f"- Gated positives: **{len(report.gated_positives)}** "
        f"(misses: {len(report.gated_positive_misses)})",
        f"- Gated negatives: **{len(report.gated_negatives)}** "
        f"(violations: {len(report.gated_negative_violations)})",
        f"- Known-issue (`?`) markers: **{len(report.known_issues)}** "
        f"(now-passing candidates: {len(report.known_issue_now_passing)})",
        "",
        "## Per-type recall (gated positives)",
        "",
        "Lenient = any final span overlapping the marker. "
        "Strict = overlapping span with the exact expected type.",
        "",
        "| Type | n | Lenient hits | Strict hits | Lenient recall | Strict recall |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for etype, total, lenient, strict, lr, sr in _per_type_recall(report.outcomes):
        lines.append(
            f"| {etype} | {total} | {lenient} | {strict} | {lr:.0%} | {sr:.0%} |"
        )

    # Totals
    gp = report.gated_positives
    if gp:
        lt = sum(1 for o in gp if o.lenient_hit)
        st = sum(1 for o in gp if o.strict_type_hit)
        lines.append(
            f"| **ALL** | **{len(gp)}** | **{lt}** | **{st}** | "
            f"**{lt / len(gp):.0%}** | **{st / len(gp):.0%}** |"
        )

    lines.extend(
        [
            "",
            "## Gated negative violations",
            "",
        ]
    )
    if report.gated_negative_violations:
        for o in report.gated_negative_violations:
            text = next(
                r.stripped_text for r in report.records if r.id == o.marker.record_id
            )
            lines.append(f"- {format_negative_violation(o, text)}")
    else:
        lines.append("_None._")

    lines.extend(
        [
            "",
            "## Known-issue markers (`?`)",
            "",
            "Status is informational only — these never fail the suite.",
            "",
        ]
    )
    for o in report.known_issues:
        m = o.marker
        if m.is_positive:
            if o.lenient_hit:
                status = "PASS (candidate for promotion to gated positive)"
                detail = (
                    ", ".join(
                        f"{s.entity_type}/{s.recognizer}" for s in o.overlapping
                    )
                    or "hit"
                )
                if o.strict_type_hit:
                    detail = f"strict type match via {detail}"
                else:
                    detail = f"lenient only via {detail}"
            else:
                status = "still missed"
                detail = "no overlapping final span"
        else:
            if o.strict_type_hit:
                status = "still leaking"
                detail = ", ".join(
                    f"{s.entity_type}/{s.recognizer}" for s in o.overlapping
                )
            else:
                status = "CLEAN (candidate for promotion to gated negative)"
                detail = "no forbidden overlap"
        value_preview = m.value.replace("\n", "\\n")
        raw_preview = m.raw.replace("\n", "\\n")
        lines.append(
            f"- `{m.record_id}` `{raw_preview}` → **{status}** ({detail}; "
            f"value={value_preview!r})"
        )

    lines.extend(["", "## Gated positive misses", ""])
    if report.gated_positive_misses:
        for o in report.gated_positive_misses:
            text = next(
                r.stripped_text for r in report.records if r.id == o.marker.record_id
            )
            lines.append(f"- {format_positive_miss(o, text)}")
    else:
        lines.append("_None (suite gate is green)._")

    lines.append("")
    return "\n".join(lines)


def write_baseline_report(
    report: EvalReport,
    path: Path | str | None = None,
) -> Path:
    out = Path(path) if path is not None else BASELINE_REPORT_PATH
    out.write_text(render_baseline_report(report), encoding="utf-8")
    return out
