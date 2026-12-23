"""
Golden-corpus gate with GLiNER enabled.

Skipped unless ``PII_GLINER_TESTS=1``. Asserts the same gated positive/negative
invariants as the plain corpus suite, plus a promotion list of known-issue
(``?``) markers that a calibration probe showed GLiNER should now hit.

Never edits ``golden_nl.jsonl`` — empirie beslist: items that still miss are
excluded from the assert with an inline comment.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

_GLINER_TESTS = os.environ.get("PII_GLINER_TESTS", "").strip().lower() in {
    "1",
    "true",
    "yes",
}

pytestmark = [
    pytest.mark.gliner,
    pytest.mark.skipif(
        not _GLINER_TESTS,
        reason="set PII_GLINER_TESTS=1 to run GLiNER corpus tests",
    ),
]

from app.analyzer import get_analyzer  # noqa: E402
from tests.corpus.corpus_eval import (  # noqa: E402
    CORPUS_PATH,
    EvalReport,
    evaluate_corpus,
    format_negative_violation,
    format_positive_miss,
    load_corpus,
    render_baseline_report,
)

BASELINE_REPORT_GLINER_PATH = (
    Path(__file__).resolve().parent / "baseline_report_gliner.md"
)

# Probe promotion list: known-issue markers that MUST lenient-hit with GLiNER.
# Format: (record_id, expected_type, value_snippet).
# If empirie fails an item at run time, move it to EXCLUDED_PROMOTIONS below
# with a comment — do not edit golden_nl.jsonl.
PROMOTION_LIST: list[tuple[str, str, str]] = [
    ("gc-001", "PERSON", "De Groot"),
    ("gc-016", "PERSON", "M. el Amrani"),
    ("gc-025", "PERSON", "Kees+Storm"),
    # gc-012 spaced BSN was promoted to gated NL_BSN (grouped pattern).
    ("gc-014", "NL_POSTCODE", "9711 gr"),
    # gc-005 / gc-015 / gc-032 (Dorpsstraat 12 / Kerkstraat 8 / Postbus 245)
    # left this list when DutchStreetAddressRecognizer promoted them to
    # gated ADDRESS in golden_nl.jsonl. A marker that is no longer a
    # known issue cannot be probed here — the lookup is against
    # ``eval_report.known_issues`` and would fail as "marker not found".
]

# Empirically still missed with current model/threshold — excluded from assert.
# Empirie beslist; do not edit golden_nl.jsonl.
# gc-015 / gc-032 (Kerkstraat 8 / Postbus 245) were excluded while
# `_select_non_overlapping` discarded whole NER ADDRESS spans that overlapped
# a winning regex NL_POSTCODE; span-trim remainders fixed that — both are now
# in PROMOTION_LIST.
EXCLUDED_PROMOTIONS: list[tuple[str, str, str]] = []


@pytest.fixture(scope="module")
def gliner_analyzer(monkeypatch_module):
    """Analyzer with GLiNER on; cache cleared before and after the module."""
    monkeypatch_module.setenv("PII_GLINER_ENABLED", "true")
    get_analyzer.cache_clear()
    analyzer = get_analyzer()
    yield analyzer
    get_analyzer.cache_clear()


@pytest.fixture(scope="module")
def monkeypatch_module():
    """Module-scoped env patcher (pytest's monkeypatch is function-scoped)."""
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope="module")
def corpus_records():
    assert CORPUS_PATH.is_file(), f"Missing golden corpus at {CORPUS_PATH}"
    records = load_corpus(CORPUS_PATH)
    assert len(records) >= 1
    return records


@pytest.fixture(scope="module")
def eval_report(gliner_analyzer, corpus_records) -> EvalReport:
    t0 = time.perf_counter()
    report = evaluate_corpus(records=corpus_records, analyzer=gliner_analyzer)
    elapsed = time.perf_counter() - t0
    # Stash wall-clock for the reporting test / pytest -s output.
    report._gliner_wall_clock_s = elapsed  # type: ignore[attr-defined]
    return report


def test_gliner_all_gated_positives_are_redacted(eval_report: EvalReport) -> None:
    misses = eval_report.gated_positive_misses
    if not misses:
        return
    lines = []
    for outcome in misses:
        text = next(
            r.stripped_text
            for r in eval_report.records
            if r.id == outcome.marker.record_id
        )
        lines.append(format_positive_miss(outcome, text))
    pytest.fail(
        f"{len(misses)} gated positive(s) missed with GLiNER:\n"
        + "\n".join(f"  - {line}" for line in lines)
    )


def test_gliner_all_gated_negatives_are_clean(eval_report: EvalReport) -> None:
    violations = eval_report.gated_negative_violations
    if not violations:
        return
    lines = []
    for outcome in violations:
        text = next(
            r.stripped_text
            for r in eval_report.records
            if r.id == outcome.marker.record_id
        )
        lines.append(format_negative_violation(outcome, text))
    pytest.fail(
        f"{len(violations)} gated negative(s) leaked with GLiNER:\n"
        + "\n".join(f"  - {line}" for line in lines)
    )


def test_gliner_promotion_list_hits(eval_report: EvalReport) -> None:
    """Known-issue markers from the probe must now lenient-hit."""
    active = [p for p in PROMOTION_LIST if p not in EXCLUDED_PROMOTIONS]
    by_key: dict[tuple[str, str, str], object] = {}
    for o in eval_report.known_issues:
        if not o.marker.is_positive:
            continue
        key = (o.marker.record_id, o.marker.entity_type, o.marker.value)
        by_key[key] = o

    failures: list[str] = []
    for record_id, etype, value in active:
        key = (record_id, etype, value)
        outcome = by_key.get(key)
        if outcome is None:
            failures.append(f"{record_id} {etype} {value!r}: marker not found in corpus")
            continue
        if not outcome.lenient_hit:  # type: ignore[attr-defined]
            failures.append(
                f"{record_id} {etype} {value!r}: still missed (no overlapping final span)"
            )
    if failures:
        pytest.fail(
            "GLiNER promotion-list misses (exclude empirically if needed):\n"
            + "\n".join(f"  - {f}" for f in failures)
        )


def test_write_gliner_baseline_report(eval_report: EvalReport) -> None:
    """Always green when GLiNER tests run: refresh the GLiNER baseline report."""
    content = render_baseline_report(eval_report)
    content = content.replace(
        "# Golden corpus baseline report",
        "# Golden corpus baseline report (GLiNER-enabled)",
        1,
    )
    content = content.replace(
        "Generated by `tests/corpus/test_golden_corpus.py` from "
        "`tests/corpus/golden_nl.jsonl` against the current analyzer + "
        "`select_spans` (empty manifest).",
        "Generated by `tests/corpus/test_golden_corpus_gliner.py` from "
        "`tests/corpus/golden_nl.jsonl` with **PII_GLINER_ENABLED=true** "
        "(DutchGLiNERRecognizer + spaCy + regex) + `select_spans` (empty manifest).",
        1,
    )
    wall = getattr(eval_report, "_gliner_wall_clock_s", None)
    if wall is not None:
        content = content.rstrip() + f"\n\n## Timing\n\n- Wall-clock evaluate_corpus: **{wall:.1f}s**\n"

    BASELINE_REPORT_GLINER_PATH.write_text(content, encoding="utf-8")
    assert BASELINE_REPORT_GLINER_PATH.is_file()
    written = BASELINE_REPORT_GLINER_PATH.read_text(encoding="utf-8")
    assert "GLiNER-enabled" in written
    assert "Per-type recall" in written

    gp = eval_report.gated_positives
    lt = sum(1 for o in gp if o.lenient_hit)
    passing = eval_report.known_issue_now_passing
    wall_s = f"{wall:.1f}s" if wall is not None else "n/a"
    print(
        f"\n[golden-corpus-gliner] gated positives {lt}/{len(gp)} lenient; "
        f"gated neg violations={len(eval_report.gated_negative_violations)}; "
        f"known-issue now-passing={len(passing)}; "
        f"wall={wall_s}; report={BASELINE_REPORT_GLINER_PATH.name}"
    )
