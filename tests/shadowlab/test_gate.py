"""IJkset: fixtures bouwen, gate-uitkomsten tellen, draagkracht rapporteren.

De scherpste tests hier gaan niet over rekenwerk maar over de vier keuzes
waar de meting op staat of valt: geen productietekst in de ijkset, dezelfde
tekst telt één keer, een gedegradeerde laag levert geen schone score op, en
een gate die naast het residual grijpt is wél een correcte doorzetbeslissing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shadowlab.gate import (
    CORPUS_CLEAN,
    CORPUS_HARD,
    FIXTURES_FILENAME,
    append_gate_trend,
    build_fixtures,
    evaluate_fixture,
    fixture_id,
    latest_benchmark,
    load_fixtures,
    merge_fixtures,
    residuals_for,
    run_benchmark,
    trials_needed,
    wilson_interval,
    write_benchmark,
    write_fixtures,
)

# ------------------------------------------------------------------ helpers


def _layer(name: str, spans: dict[str, list[tuple[int, int]]], *, fails: set[str] | None = None):
    """Nep-laag: geeft per tekst vaste spans terug, met optionele degradatie."""
    stats = {"parse_failures": 0, "discarded": 0}
    fails = fails or set()

    def layer_fn(masked: str, record: dict) -> list[dict]:
        if masked in fails:
            stats["parse_failures"] += 1
            return []
        return [
            {
                "request_id": record.get("request_id"),
                "layer": name,
                "type": "PERSON",
                "start": start,
                "end": end,
                "snippet": masked[start:end],
                "score": 0.9,
            }
            for start, end in spans.get(masked, [])
        ]

    def reset_stats() -> None:
        stats["parse_failures"] = 0
        stats["discarded"] = 0

    layer_fn.stats = stats
    layer_fn.reset_stats = reset_stats
    return (name, layer_fn)


def _fixture(fid: str, corpus: str, text: str, residuals: list[dict] | None = None) -> dict:
    return {
        "fixture_version": 1,
        "fixture_id": fid,
        "corpus": corpus,
        "redacted_text": text,
        "residuals": residuals or [],
    }


# ----------------------------------------------------------------- opbouw


def test_hard_and_clean_corpus_split_on_ground_truth() -> None:
    manifest = {
        "req-lek": [{"type": "PERSON", "surface": "Marieke de Vries", "difficulty": "plain"}],
        "req-schoon": [{"type": "NL_BSN", "surface": "999990123", "difficulty": "plain"}],
    }
    records = [
        {
            "request_id": "req-lek",
            "source": "shadowlab-canary",
            "redacted_text": "Intake voor Marieke de Vries afgerond.",
        },
        {
            "request_id": "req-schoon",
            "source": "shadowlab-canary",
            "redacted_text": "Intake voor <PERSON_a1b2> (BSN <NL_BSN_c3d4>).",
        },
    ]

    fixtures = build_fixtures(records, manifest, batch_id="b1")

    by_corpus = {f["corpus"]: f for f in fixtures}
    assert set(by_corpus) == {CORPUS_HARD, CORPUS_CLEAN}
    assert by_corpus[CORPUS_HARD]["residuals"][0]["kind"] == "missed"
    assert by_corpus[CORPUS_CLEAN]["residuals"] == []


def test_production_records_never_enter_the_fixture_set() -> None:
    """De ijkset overleeft de bewaartermijn; cliënttekst hoort er niet in.

    Een productierecord draagt geen manifestregel en geen canary-bron. Beide
    toetsen moeten hem weren, ook als de tekst er onschuldig uitziet.
    """
    records = [
        {
            "request_id": "req-productie",
            "source": "demo-app",
            "redacted_text": "Cliënt gebeld over de afspraak.",
        }
    ]

    assert build_fixtures(records, {}) == []


def test_canary_without_manifest_line_is_skipped() -> None:
    """Zonder ground truth is 'geen vondst' niet te onderscheiden van 'gemist'."""
    records = [
        {
            "request_id": "req-onbekend",
            "source": "shadowlab-canary",
            "redacted_text": "Iets zonder manifest.",
        }
    ]

    assert build_fixtures(records, {}) == []


def test_partial_leak_lands_in_the_hard_corpus() -> None:
    manifest = {
        "req": [{"type": "PERSON", "surface": "Marieke de Vries", "difficulty": "mangled"}]
    }
    records = [
        {
            "request_id": "req",
            "source": "shadowlab-canary",
            "redacted_text": "Betreft <PERSON_a1b2> Vries, dossier gesloten.",
        }
    ]

    fixtures = build_fixtures(records, manifest)

    assert fixtures[0]["corpus"] == CORPUS_HARD
    assert fixtures[0]["residuals"][0]["kind"] == "partial"


def test_same_text_from_two_nights_counts_once() -> None:
    """Het 300-records-corpus wordt periodiek opnieuw geïnjecteerd.

    Nieuwe request_id's, dezelfde surfaces, dezelfde tekst. Zonder dedup op
    de tekst leest dat als twee onafhankelijke metingen terwijl het dezelfde
    meting is — precies de fout die in de trendreeks zat.
    """
    manifest = {
        "nacht-1": [{"type": "PERSON", "surface": "Jan Bakker", "difficulty": "plain"}],
        "nacht-2": [{"type": "PERSON", "surface": "Jan Bakker", "difficulty": "plain"}],
    }
    text = "Melding van Jan Bakker ontvangen."
    first = build_fixtures(
        [{"request_id": "nacht-1", "source": "shadowlab-canary", "redacted_text": text}],
        manifest,
        batch_id="b1",
    )
    second = build_fixtures(
        [{"request_id": "nacht-2", "source": "shadowlab-canary", "redacted_text": text}],
        manifest,
        batch_id="b2",
    )

    merged, added = merge_fixtures(first, second)

    assert added == 0
    assert len(merged) == 1
    assert merged[0]["origin"]["batch_id"] == "b1"  # herkomst blijft die van de eerste


def test_residuals_for_reports_every_occurrence() -> None:
    residuals = residuals_for(
        "Jan Bakker belde. Later belde Jan Bakker opnieuw.",
        [{"type": "PERSON", "surface": "Jan Bakker", "difficulty": "plain"}],
    )
    assert len(residuals) == 2
    assert all(r["kind"] == "missed" for r in residuals)


# --------------------------------------------------------------- benchmark


def test_gate_recall_counts_records_not_spans() -> None:
    """Twee lekken in één record, één gezien: de zaak is correct doorgezet.

    De spanmeting in het nachtrapport maakt hier 50% van; voor de
    doorzetbeslissing is dit een volle treffer.
    """
    text = "Jan Bakker en Piet Jansen"
    fixture = _fixture(
        "f1",
        CORPUS_HARD,
        text,
        [
            {"type": "PERSON", "surface": "Jan Bakker", "start": 0, "end": 10, "difficulty": "plain"},
            {"type": "PERSON", "surface": "Piet Jansen", "start": 14, "end": 25, "difficulty": "plain"},
        ],
    )
    layers = [_layer("presidio", {text: [(0, 10)]})]

    result = run_benchmark([fixture], layers)

    assert result["stack"]["gate_recall"] == 1.0
    assert result["stack"]["hard"] == 1
    assert result["stack"]["detected"] == 1


def test_routing_recall_separates_lucky_hits_from_detection() -> None:
    """Een vondst náást het residual zet de zaak wél door, maar detecteert niet."""
    text = "Jan Bakker en iets anders"
    fixture = _fixture(
        "f1",
        CORPUS_HARD,
        text,
        [{"type": "PERSON", "surface": "Jan Bakker", "start": 0, "end": 10, "difficulty": "plain"}],
    )
    layers = [_layer("presidio", {text: [(14, 24)]})]

    result = run_benchmark([fixture], layers)

    assert result["stack"]["gate_recall"] == 0.0
    assert result["stack"]["routing_recall"] == 1.0


def test_false_positive_rate_uses_the_clean_corpus() -> None:
    clean_flagged = "Dossier van Jan Bakker gesloten"
    clean_quiet = "Dossier gesloten"
    fixtures = [
        _fixture("f1", CORPUS_CLEAN, clean_flagged),
        _fixture("f2", CORPUS_CLEAN, clean_quiet),
    ]
    layers = [_layer("presidio", {clean_flagged: [(0, 7)]})]

    result = run_benchmark(fixtures, layers)

    assert result["stack"]["clean_scored"] == 2
    assert result["stack"]["clean_flagged"] == 1
    assert result["stack"]["false_positive_rate"] == 0.5
    assert result["stack"]["gate_recall"] is None  # geen hard corpus, geen recall


def test_degraded_layer_counts_as_a_miss_not_as_clean() -> None:
    """Fail-open is de gevaarlijkste faalvorm van een gate.

    ``layer_ollama`` slaat een chunk over bij een time-out of onparseerbaar
    antwoord. Het record levert dan geen vondsten en oogt schoon. In het harde
    corpus moet dat een misser zijn, niet een gemiste kans om te scoren.
    """
    text = "Jan Bakker lekte"
    fixture = _fixture(
        "f1",
        CORPUS_HARD,
        text,
        [{"type": "PERSON", "surface": "Jan Bakker", "start": 0, "end": 10, "difficulty": "plain"}],
    )
    layers = [_layer("ollama", {}, fails={text})]

    result = run_benchmark([fixture], layers)

    assert result["stack"]["gate_recall"] == 0.0
    assert result["stack"]["hard_degraded"] == 1
    assert result["misses"][0]["degraded"] is True


def test_degraded_clean_record_falls_outside_the_fp_denominator() -> None:
    """'Niet gevlagd' mag daar niet 'niet gekeken' betekenen."""
    text = "Schoon dossier"
    fixtures = [_fixture("f1", CORPUS_CLEAN, text)]
    layers = [_layer("ollama", {}, fails={text})]

    result = run_benchmark(fixtures, layers)

    assert result["stack"]["clean"] == 1
    assert result["stack"]["clean_degraded"] == 1
    assert result["stack"]["clean_scored"] == 0
    assert result["stack"]["false_positive_rate"] is None


def test_per_layer_and_stack_are_reported_separately() -> None:
    """De vraag is of één lokale LLM de gate kan zijn, niet of de stapel dat kan."""
    text = "Jan Bakker lekte"
    fixture = _fixture(
        "f1",
        CORPUS_HARD,
        text,
        [{"type": "PERSON", "surface": "Jan Bakker", "start": 0, "end": 10, "difficulty": "plain"}],
    )
    layers = [_layer("gliner", {text: [(0, 10)]}), _layer("ollama", {})]

    result = run_benchmark([fixture], layers)

    assert result["stack"]["gate_recall"] == 1.0
    assert result["per_layer"]["gliner"]["gate_recall"] == 1.0
    assert result["per_layer"]["ollama"]["gate_recall"] == 0.0


def test_evidence_block_answers_with_a_count_not_a_percentage() -> None:
    text = "Jan Bakker lekte"
    fixture = _fixture(
        "f1",
        CORPUS_HARD,
        text,
        [{"type": "PERSON", "surface": "Jan Bakker", "start": 0, "end": 10, "difficulty": "plain"}],
    )
    layers = [_layer("presidio", {text: [(0, 10)]})]

    result = run_benchmark([fixture], layers, target_miss_rate=0.001)

    evidence = result["evidence"]
    assert evidence["clean_sweep"] is True
    assert evidence["trials_needed"] == 3000
    assert evidence["trials_have"] == 1
    assert evidence["trials_short"] == 2999


# --------------------------------------------------------------- statistiek


def test_wilson_keeps_an_honest_lower_bound_at_a_perfect_score() -> None:
    """30/30 is geen zekerheid; de normale benadering zou breedte nul geven."""
    low, high = wilson_interval(30, 30)
    assert high == 1.0
    assert 0.85 < low < 0.95


def test_wilson_without_observations_is_none() -> None:
    assert wilson_interval(0, 0) is None


@pytest.mark.parametrize(
    ("target", "expected"),
    [(0.001, 3000), (0.01, 300), (0.05, 60)],
)
def test_trials_needed_follows_the_rule_of_three(target: float, expected: int) -> None:
    assert trials_needed(target) == expected


# ------------------------------------------------------------------- opslag


def test_fixture_roundtrip_and_id_stability(tmp_path: Path) -> None:
    path = tmp_path / FIXTURES_FILENAME
    rows = [_fixture(fixture_id("tekst"), CORPUS_CLEAN, "tekst")]

    write_fixtures(path, rows)

    assert load_fixtures(path) == rows
    assert fixture_id("tekst") == fixture_id("tekst")
    assert fixture_id("tekst") != fixture_id("andere tekst")
    assert not list(tmp_path.glob("*.part")), "tijdelijk bestand niet opgeruimd"


def test_benchmark_is_written_and_found_back(tmp_path: Path) -> None:
    result = {"kind": "gate-benchmark", "timestamp": "2026-08-18T09:00:00+00:00", "stack": {}}

    path = write_benchmark(result, tmp_path)

    assert path.exists()
    assert latest_benchmark(tmp_path) == result


def test_latest_benchmark_picks_the_newest_stamp(tmp_path: Path) -> None:
    write_benchmark({"timestamp": "2026-08-01T09:00:00+00:00", "marker": "oud"}, tmp_path)
    write_benchmark({"timestamp": "2026-08-18T09:00:00+00:00", "marker": "nieuw"}, tmp_path)

    assert latest_benchmark(tmp_path)["marker"] == "nieuw"


def test_gate_trend_row_carries_its_denominators(tmp_path: Path) -> None:
    """Het nachtelijke trend.jsonl draagt alleen ratio's en is daardoor niet te poolen.

    Deze reeks moet die fout niet herhalen: zonder noemer is een reeks na de
    bewaartermijn niet meer na te rekenen, en dat is precies het materiaal dat
    richting DPO als bewijs meegaat.
    """
    result = run_benchmark(
        [_fixture("f1", CORPUS_HARD, "Jan Bakker", [
            {"type": "PERSON", "surface": "Jan Bakker", "start": 0, "end": 10, "difficulty": "plain"}
        ])],
        [_layer("presidio", {"Jan Bakker": [(0, 10)]})],
    )

    path = append_gate_trend(result, tmp_path)

    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert row["hard"] == 1
    assert row["detected"] == 1
    assert row["gate_recall"] == 1.0
    assert row["per_layer"]["presidio"]["hard"] == 1


def test_evaluate_fixture_masks_redaction_tokens() -> None:
    """De placeholders van de redactor zijn geen PII en mogen niet meetellen.

    Het tokenformaat is dat van ``app.pseudonymizer.TOKEN_PATTERN``
    (``<TYPE_hex>``, minstens vier hexcijfers) — een verzonnen vorm als
    ``<PERSON_1>`` wordt níét gemaskeerd en zou de test groen houden op een
    aanname die in productie niet geldt.
    """
    text = "Cliënt <PERSON_a1b2c3> gebeld"
    fixture = _fixture("f1", CORPUS_CLEAN, text)
    seen: list[str] = []

    def spy(masked: str, record: dict) -> list[dict]:
        seen.append(masked)
        return []

    spy.stats = {}
    outcome = evaluate_fixture(fixture, [("spy", spy)])

    assert outcome["stack"]["routed"] is False
    assert "<PERSON_1>" not in seen[0], f"token niet gemaskeerd: {seen[0]}"
