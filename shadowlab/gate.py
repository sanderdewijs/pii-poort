"""
Gate-ijkpunt: meet of de controle-laag betrouwbaar bepáált dát er nog PII staat.

Waarom dit naast de nachtelijke recall bestaat
----------------------------------------------
Het nachtrapport meet de *redactor* (``strict_recall``) en, als bijvangst, hoe
vaak de lagen een lek zagen (``analysis_recall``). Dat tweede getal lijkt op de
vraag die er voor de doorzetbeslissing toe doet, maar beantwoordt hem niet:

* **Andere eenheid.** ``analysis_recall`` telt per injectie-span; de gate
  beslist per record — gaat deze zaak naar een mens, ja of nee. Een record met
  twee lekken waarvan er één gezien wordt, is correct doorgezet en telt hier
  dus als treffer, terwijl de spanmeting er 50% van maakt.
* **Ander subject.** ``analysis_recall`` is de héle stapel. Wie wil weten of
  *een lokale LLM* de gate kan zijn, heeft het cijfer per laag nodig.
* **Geen kostenkant.** Een gate die alles doorzet haalt 100% recall en is
  waardeloos. Zonder vals-positieven per record zegt recall alleen niets.
* **Te weinig waarnemingen.** De gate-meting leeft van lekken, en juist die
  worden zeldzamer naarmate de redactor beter wordt. De nachtstroom levert er
  een handvol per week; op dat aantal is geen uitspraak te doen die verder gaat
  dan "ergens boven de 90%".

Vandaar een vaste ijkset die *accumuleert* in plaats van te verlopen: elk lek
dat de redactor ooit produceerde wordt hier bevroren en blijft meetellen. De
nachtrun blijft doen wat hij deed; dit is het meetpunt ernaast.

Twee corpora
------------
* **hard** — geredigeerde records met minstens één bekend residual. Meet
  gate-recall: hoe vaak zet de gate een zaak die PII bevat door naar een mens?
* **schoon** — geredigeerde records waarvan vaststaat dat er géén PII meer in
  staat. Meet de vals-positieven: hoeveel zaken gaan onnodig naar een mens?

Alleen canary-tekst
-------------------
Beide corpora bestaan uitsluitend uit synthetische canary-records. Dat is geen
netheid maar een harde eis: de ijkset is een blijvend bestand dat de
bewaartermijn overleeft, en daar hoort geen cliënttekst in. Het maakt het
schone corpus bovendien pas bruikbaar — bij een canary staat vast dat álle PII
uit de injecties kwam (de sjabloonteksten in :mod:`shadowlab.canary.templates`
bevatten zelf geen persoonsgegevens), dus "alle injecties schoon" betekent
werkelijk "hier hoort niets meer te staan". Bij productietekst weet niemand
dat, en zou elke vondst zowel een terechte als een onterechte vlag kunnen zijn.

Dedup op de tekst
-----------------
Fixtures krijgen hun id uit een hash van de geredigeerde tekst. Dat lost een
telfout op die in de trendreeks wél zat: het 300-records-corpus wordt periodiek
opnieuw geïnjecteerd, met nieuwe request_id's maar dezelfde 519 surfaces. Twee
zulke nachten lezen als twee onafhankelijke metingen terwijl het dezelfde
meting is. Op tekst-hash vallen ze samen tot één fixture.

Degradatie telt niet als schoon
-------------------------------
Faalt een laag op een record (time-out, onparseerbaar antwoord), dan levert die
laag geen vondsten en ziet het record er schóner uit dan het is —
:mod:`shadowlab.analyze.layer_ollama` slaat de chunk over en gaat door. Voor een
gate is dat de gevaarlijkste faalvorm. Daarom:

* hard corpus — een gedegradeerd record dat niet gedetecteerd werd, telt als
  misser. Niet als excuus.
* schoon corpus — een gedegradeerd record valt buiten de vals-positief-noemer,
  want "niet gevlagd" kan daar ook "niet gekeken" betekenen.

Beide keuzes wijzen dezelfde kant op: het cijfer mag de gate niet vleien.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.pseudonymizer import mask_tokens
from shadowlab.analyze.pipeline import (
    CANARY_SOURCES,
    LayerFn,
    find_leaked_fragments,
    find_occurrences,
    spans_overlap,
)

FIXTURES_FILENAME = "gate-fixtures.jsonl"
"""Vaste ijkset. Groeit aan, verloopt niet — zie ``prune``-uitzondering."""

GATE_TREND_FILENAME = "gate-trend.jsonl"
BENCHMARK_PREFIX = "gate-benchmark-"

CORPUS_HARD = "hard"
CORPUS_CLEAN = "schoon"
CORPORA = (CORPUS_HARD, CORPUS_CLEAN)

FIXTURE_VERSION = 1

# Rule of three: bij nul missers op n waarnemingen ligt de 95%-bovengrens van
# de miskans op 3/n. Omgekeerd is dit hoeveel schone waarnemingen een claim
# van "hoogstens p" nodig heeft.
DEFAULT_TARGET_MISS_RATE = 0.001


# --------------------------------------------------------------- statistiek


def wilson_interval(
    successes: int, trials: int, *, z: float = 1.96
) -> tuple[float, float] | None:
    """Wilson score-interval voor een verhouding, of None zonder waarnemingen.

    Niet het normale-benadering-interval: dat geeft bij 30/30 een interval van
    breedte nul en suggereert daarmee zekerheid die er niet is. Wilson houdt
    aan de randen een eerlijke ondergrens over, en juist die ondergrens is het
    getal waar een DPO naar vraagt.
    """
    if trials <= 0:
        return None
    p = successes / trials
    denom = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denom
    margin = (
        z
        * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials))
        / denom
    )
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def trials_needed(target_miss_rate: float = DEFAULT_TARGET_MISS_RATE) -> int:
    """Waarnemingen zonder misser die een miskans ≤ target onderbouwen (95%).

    De regel van drie. Staat in het rapport omdat het antwoord op "kunnen we
    100% claimen" bijna nooit een percentage is maar een aantal: zoveel
    schone waarnemingen heb je nog nodig, en bij de huidige aanwas duurt dat
    zo lang.
    """
    if target_miss_rate <= 0:
        return 0
    return math.ceil(3.0 / target_miss_rate)


# ------------------------------------------------------------------ fixtures


def fixture_id(redacted_text: str) -> str:
    """Id uit de tekst zelf, zodat hetzelfde record nooit dubbel meetelt."""
    digest = hashlib.sha256(redacted_text.encode("utf-8")).hexdigest()
    return digest[:16]


def is_canary_record(record: dict[str, Any], injections: list[dict[str, Any]]) -> bool:
    """Canary op bronveld óf op ground truth in het manifest.

    Dezelfde dubbele toets als ``analyze_batch``: canaries van vóór de eigen
    bronwaarde dragen nog die van de bronapplicatie en zijn alleen aan hun manifest te
    herkennen.
    """
    source = str(record.get("source") or "")
    return source in CANARY_SOURCES or bool(injections)


def residuals_for(
    redacted: str, injections: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Bekende residuals in deze geredigeerde tekst, met span.

    Exact dezelfde classificatie als het nachtrapport (volledige surface →
    ``missed``, anders lekkende woordfragmenten → ``partial``), zodat een
    fixture nooit een andere waarheid draagt dan de batch waar hij uit komt.
    """
    found: list[dict[str, Any]] = []
    for injection in injections:
        surface = str(injection["surface"])
        inj_type = str(injection["type"])
        difficulty = str(injection.get("difficulty", "unknown"))
        occurrences = find_occurrences(redacted, surface)
        if occurrences:
            for start, end in occurrences:
                found.append(
                    {
                        "kind": "missed",
                        "type": inj_type,
                        "surface": surface,
                        "difficulty": difficulty,
                        "start": start,
                        "end": end,
                    }
                )
            continue
        for hit in find_leaked_fragments(surface, redacted):
            found.append(
                {
                    "kind": "partial",
                    "type": inj_type,
                    "surface": surface,
                    "difficulty": difficulty,
                    "start": int(hit["start"]),
                    "end": int(hit["end"]),
                    "fragment": hit["fragment"],
                }
            )
    return found


def build_fixtures(
    records: Iterable[dict[str, Any]],
    manifest_index: dict[str, list[dict[str, Any]]],
    *,
    batch_id: str = "",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Zet canary-records om in ijkset-fixtures (hard + schoon).

    Productierecords en records zonder ground truth worden overgeslagen: van
    de eerste mag de tekst hier niet komen, van de tweede is niet vast te
    stellen in welk corpus ze horen.
    """
    stamp = (now or datetime.now(UTC)).isoformat()
    out: list[dict[str, Any]] = []
    for record in records:
        request_id = str(record.get("request_id", ""))
        injections = manifest_index.get(request_id, [])
        if not is_canary_record(record, injections):
            continue
        if not injections:
            # Canary zonder manifestregel: we weten niet wat erin zat, dus
            # ook niet of "geen vondst" schoon of gemist betekent.
            continue
        redacted = str(record.get("redacted_text") or "")
        if not redacted:
            continue
        residuals = residuals_for(redacted, injections)
        out.append(
            {
                "fixture_version": FIXTURE_VERSION,
                "fixture_id": fixture_id(redacted),
                "corpus": CORPUS_HARD if residuals else CORPUS_CLEAN,
                "redacted_text": redacted,
                "residuals": residuals,
                "injections": len(injections),
                "origin": {
                    "batch_id": batch_id,
                    "request_id": request_id,
                    "record_timestamp": record.get("timestamp"),
                    "source": record.get("source"),
                },
                "added": stamp,
            }
        )
    return out


def merge_fixtures(
    existing: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """Voeg nieuwe fixtures toe, dedupliceer op ``fixture_id``.

    Bestaande fixtures worden nooit overschreven: hun ``added``-stempel en
    herkomst zijn onderdeel van het bewijsmateriaal.
    """
    merged = list(existing)
    seen = {str(f.get("fixture_id")) for f in merged}
    added = 0
    for fixture in incoming:
        key = str(fixture.get("fixture_id"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(fixture)
        added += 1
    return merged, added


def load_fixtures(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def write_fixtures(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)


# ----------------------------------------------------------------- benchmark


def _stats_delta(before: dict[str, int], after: dict[str, int]) -> int:
    """Hoeveel fouten een laag op dít record maakte (parse/transport)."""
    return int(after.get("parse_failures", 0)) - int(before.get("parse_failures", 0))


def _layer_stats(layer_fn: LayerFn) -> dict[str, int]:
    stats = getattr(layer_fn, "stats", None)
    return dict(stats) if isinstance(stats, dict) else {}


def evaluate_fixture(
    fixture: dict[str, Any], layers: list[tuple[str, LayerFn]]
) -> dict[str, Any]:
    """Draai de lagen over één fixture en bepaal de gate-uitkomst per laag.

    Twee uitkomsten per laag, want ze beantwoorden verschillende vragen:

    * ``detected`` — raakte de laag het bekende residual? Dat is detectie.
    * ``routed``   — vond de laag hier iets, wat dan ook? Dat is de
      werkelijke doorzetbeslissing: een zaak gaat naar een mens zodra er íets
      opvalt, ook als dat toevallig naast het residual valt.

    ``routed`` is altijd ≥ ``detected``; het verschil is precies de zone waar
    de gate om de goede reden het juiste doet, en dat hoort zichtbaar te zijn.
    """
    redacted = str(fixture.get("redacted_text") or "")
    masked = mask_tokens(redacted)
    residuals = fixture.get("residuals") or []
    record = {"request_id": f"fixture:{fixture.get('fixture_id')}"}

    per_layer: dict[str, dict[str, Any]] = {}
    all_findings: list[dict[str, Any]] = []
    for name, layer_fn in layers:
        before = _layer_stats(layer_fn)
        findings = layer_fn(masked, record)
        after = _layer_stats(layer_fn)
        degraded = _stats_delta(before, after) > 0

        detected = any(
            spans_overlap(
                int(f["start"]), int(f["end"]), int(r["start"]), int(r["end"])
            )
            for f in findings
            for r in residuals
        )
        per_layer[name] = {
            "findings": len(findings),
            "detected": detected,
            "routed": bool(findings),
            "degraded": degraded,
        }
        all_findings.extend(findings)

    stack_detected = any(v["detected"] for v in per_layer.values())
    stack_degraded = any(v["degraded"] for v in per_layer.values())
    return {
        "fixture_id": fixture.get("fixture_id"),
        "corpus": fixture.get("corpus"),
        "residuals": len(residuals),
        "per_layer": per_layer,
        "stack": {
            "findings": len(all_findings),
            "detected": stack_detected,
            "routed": bool(all_findings),
            "degraded": stack_degraded,
        },
    }


def _blank_tally() -> dict[str, int]:
    return {
        "hard": 0,
        "detected": 0,
        "routed": 0,
        "hard_degraded": 0,
        "clean": 0,
        "clean_flagged": 0,
        "clean_degraded": 0,
    }


def _tally(bucket: dict[str, int], corpus: str, outcome: dict[str, Any]) -> None:
    if corpus == CORPUS_HARD:
        bucket["hard"] += 1
        # Degradatie is hier geen excuus: niet gedetecteerd is een misser,
        # ook als de laag onderweg stukliep.
        if outcome["detected"]:
            bucket["detected"] += 1
        if outcome["routed"]:
            bucket["routed"] += 1
        if outcome["degraded"]:
            bucket["hard_degraded"] += 1
        return
    bucket["clean"] += 1
    if outcome["degraded"]:
        # "Niet gevlagd" kan hier ook "niet gekeken" betekenen; buiten de
        # noemer houden is eerlijker dan hem als geslaagd tellen.
        bucket["clean_degraded"] += 1
        return
    if outcome["routed"]:
        bucket["clean_flagged"] += 1


def _rates(bucket: dict[str, int]) -> dict[str, Any]:
    hard = bucket["hard"]
    clean_scored = bucket["clean"] - bucket["clean_degraded"]
    recall = bucket["detected"] / hard if hard else None
    routing = bucket["routed"] / hard if hard else None
    fp = bucket["clean_flagged"] / clean_scored if clean_scored else None
    recall_ci = wilson_interval(bucket["detected"], hard)
    fp_ci = wilson_interval(bucket["clean_flagged"], clean_scored)
    return {
        **bucket,
        "clean_scored": clean_scored,
        "gate_recall": recall,
        "gate_recall_ci": list(recall_ci) if recall_ci else None,
        "routing_recall": routing,
        "false_positive_rate": fp,
        "false_positive_rate_ci": list(fp_ci) if fp_ci else None,
    }


def run_benchmark(
    fixtures: list[dict[str, Any]],
    layers: list[tuple[str, LayerFn]],
    *,
    target_miss_rate: float = DEFAULT_TARGET_MISS_RATE,
    now: datetime | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    """Draai de ijkset en vat hem samen per laag en voor de stapel."""
    for _name, layer_fn in layers:
        reset = getattr(layer_fn, "reset_stats", None)
        if callable(reset):
            reset()

    layer_names = [name for name, _ in layers]
    stack_bucket = _blank_tally()
    layer_buckets: dict[str, dict[str, int]] = {n: _blank_tally() for n in layer_names}
    misses: list[dict[str, Any]] = []
    by_type: Counter[str] = Counter()
    missed_by_type: Counter[str] = Counter()
    by_difficulty: Counter[str] = Counter()
    missed_by_difficulty: Counter[str] = Counter()

    for index, fixture in enumerate(fixtures, start=1):
        corpus = str(fixture.get("corpus") or CORPUS_CLEAN)
        outcome = evaluate_fixture(fixture, layers)
        _tally(stack_bucket, corpus, outcome["stack"])
        for name in layer_names:
            _tally(layer_buckets[name], corpus, outcome["per_layer"][name])

        if corpus == CORPUS_HARD:
            for residual in fixture.get("residuals") or []:
                by_type[str(residual.get("type"))] += 1
                by_difficulty[str(residual.get("difficulty"))] += 1
                if not outcome["stack"]["detected"]:
                    missed_by_type[str(residual.get("type"))] += 1
                    missed_by_difficulty[str(residual.get("difficulty"))] += 1
            if not outcome["stack"]["detected"]:
                misses.append(
                    {
                        "fixture_id": fixture.get("fixture_id"),
                        "types": sorted(
                            {
                                str(r.get("type"))
                                for r in fixture.get("residuals") or []
                            }
                        ),
                        "difficulties": sorted(
                            {
                                str(r.get("difficulty"))
                                for r in fixture.get("residuals") or []
                            }
                        ),
                        "degraded": outcome["stack"]["degraded"],
                        "routed": outcome["stack"]["routed"],
                    }
                )
        if progress is not None:
            progress(index, len(fixtures))

    stack = _rates(stack_bucket)
    needed = trials_needed(target_miss_rate)
    return {
        "kind": "gate-benchmark",
        "timestamp": (now or datetime.now(UTC)).isoformat(),
        "layers": layer_names,
        "fixtures": len(fixtures),
        "stack": stack,
        "per_layer": {n: _rates(b) for n, b in layer_buckets.items()},
        "residuals_by_type": dict(sorted(by_type.items())),
        "missed_by_type": dict(sorted(missed_by_type.items())),
        "residuals_by_difficulty": dict(sorted(by_difficulty.items())),
        "missed_by_difficulty": dict(sorted(missed_by_difficulty.items())),
        "misses": misses,
        # De vraag "kunnen we 100% claimen" heeft een aantal als antwoord,
        # geen percentage. Deze twee velden zijn dat aantal.
        "evidence": {
            "target_miss_rate": target_miss_rate,
            "trials_needed": needed,
            "trials_have": stack_bucket["hard"],
            "trials_short": max(0, needed - stack_bucket["hard"]),
            "clean_sweep": stack_bucket["detected"] == stack_bucket["hard"],
        },
        "layer_stats": {
            name: _layer_stats(fn) for name, fn in layers if _layer_stats(fn)
        },
    }


def benchmark_path(report_dir: Path, timestamp: str) -> Path:
    stamp = re.sub(r"[^0-9T]", "", timestamp.replace("-", "").replace(":", ""))[:15]
    return report_dir / f"{BENCHMARK_PREFIX}{stamp}Z.json"


def write_benchmark(result: dict[str, Any], report_dir: Path) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    path = benchmark_path(report_dir, str(result.get("timestamp", "")))
    path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def append_gate_trend(result: dict[str, Any], report_dir: Path) -> Path:
    """Eén regel per ijkrun — mét tellers, niet alleen verhoudingen.

    Het nachtelijke ``trend.jsonl`` draagt alleen ratio's. Daardoor zijn
    nachten niet te poolen en is een reeks na de bewaartermijn niet meer na te
    rekenen. Deze reeks maakt die fout niet: de noemers staan erbij.
    """
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / GATE_TREND_FILENAME
    stack = result.get("stack") or {}
    row = {
        "timestamp": result.get("timestamp"),
        "layers": result.get("layers"),
        "fixtures": result.get("fixtures"),
        "hard": stack.get("hard"),
        "detected": stack.get("detected"),
        "routed": stack.get("routed"),
        "clean_scored": stack.get("clean_scored"),
        "clean_flagged": stack.get("clean_flagged"),
        "gate_recall": stack.get("gate_recall"),
        "gate_recall_ci": stack.get("gate_recall_ci"),
        "false_positive_rate": stack.get("false_positive_rate"),
        "per_layer": {
            name: {
                "hard": bucket.get("hard"),
                "detected": bucket.get("detected"),
                "gate_recall": bucket.get("gate_recall"),
                "clean_scored": bucket.get("clean_scored"),
                "clean_flagged": bucket.get("clean_flagged"),
                "false_positive_rate": bucket.get("false_positive_rate"),
            }
            for name, bucket in (result.get("per_layer") or {}).items()
        },
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def latest_benchmark(report_dir: Path) -> dict[str, Any] | None:
    """Meest recente ijkrun uit de rapportmap, of None.

    Op bestandsnaam en niet op mtime: de rapportstap herschrijft bestanden,
    de stempel in de naam beweegt niet mee (zelfde reden als in
    :mod:`shadowlab.retention`).
    """
    if not report_dir.is_dir():
        return None
    paths = sorted(report_dir.glob(f"{BENCHMARK_PREFIX}*.json"))
    if not paths:
        return None
    try:
        return json.loads(paths[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


__all__ = [
    "BENCHMARK_PREFIX",
    "CORPORA",
    "CORPUS_CLEAN",
    "CORPUS_HARD",
    "FIXTURES_FILENAME",
    "GATE_TREND_FILENAME",
    "append_gate_trend",
    "benchmark_path",
    "build_fixtures",
    "evaluate_fixture",
    "fixture_id",
    "latest_benchmark",
    "load_fixtures",
    "merge_fixtures",
    "residuals_for",
    "run_benchmark",
    "trials_needed",
    "wilson_interval",
    "write_benchmark",
    "write_fixtures",
]
