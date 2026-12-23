"""
Golden-corpus regression gate.

Two hard assertions (all gated positives hit; all gated negatives clean) plus
a reporting test that always passes and refreshes ``baseline_report.md``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import get_analyzer  # noqa: E402
from tests.corpus.corpus_eval import (  # noqa: E402
    BASELINE_REPORT_PATH,
    CORPUS_PATH,
    EvalReport,
    evaluate_corpus,
    format_negative_violation,
    format_positive_miss,
    load_corpus,
    write_baseline_report,
)


@pytest.fixture(scope="module")
def analyzer():
    """Load spaCy/Presidio once for the whole corpus module."""
    return get_analyzer()


@pytest.fixture(scope="module")
def corpus_records():
    assert CORPUS_PATH.is_file(), f"Missing golden corpus at {CORPUS_PATH}"
    records = load_corpus(CORPUS_PATH)
    assert len(records) >= 1
    return records


@pytest.fixture(scope="module")
def eval_report(analyzer, corpus_records) -> EvalReport:
    return evaluate_corpus(records=corpus_records, analyzer=analyzer)


def test_all_gated_positives_are_redacted(eval_report: EvalReport) -> None:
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
        f"{len(misses)} gated positive(s) missed by the engine:\n"
        + "\n".join(f"  - {line}" for line in lines)
    )


def test_all_gated_negatives_are_clean(eval_report: EvalReport) -> None:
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
        f"{len(violations)} gated negative(s) leaked:\n"
        + "\n".join(f"  - {line}" for line in lines)
    )


def test_write_baseline_report(eval_report: EvalReport) -> None:
    """Always green: refresh the versioned baseline numbers."""
    path = write_baseline_report(eval_report, BASELINE_REPORT_PATH)
    assert path.is_file()
    content = path.read_text(encoding="utf-8")
    assert "Per-type recall" in content
    assert "Known-issue markers" in content
    # Surface a short summary in pytest output (-s) without failing.
    gp = eval_report.gated_positives
    lt = sum(1 for o in gp if o.lenient_hit)
    print(
        f"\n[golden-corpus] gated positives {lt}/{len(gp)} lenient; "
        f"gated neg violations={len(eval_report.gated_negative_violations)}; "
        f"known-issue now-passing={len(eval_report.known_issue_now_passing)}; "
        f"report={path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path}"
    )
