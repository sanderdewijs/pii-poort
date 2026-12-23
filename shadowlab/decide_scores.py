"""Nachtelijk scoren van restlek-kandidaten met decide(); alleen de verdeling blijft.

Waarom dit bestand bestaat
--------------------------
Findings vallen onder dertig dagen retentie, verdicts niet. Na
een maand had nog maar een deel een snippet, en elke volgende meting draaide
op een kleinere set dan de vorige. Een
kalibratieset die met de retentie mee krimpt is geen set.

De oplossing: de nachtrun scoort zelf, zolang de snippet er nog is, en bewaart
per kandidaat uitsluitend de kansverdeling en de sleutel waarmee een verdict
er later aan te koppelen is. De tekst blijft in de findings en vervalt met de
bewaartermijn; de score overleeft.

Wat er in een regel staat, en wat niet
--------------------------------------
Sleutel: ``batch_id``, ``request_id``, ``span`` — dezelfde als het
verdict-grootboek. Meetsleutel: ``schema``, ``model``, ``quant``,
``labelset_hash``, ``prompt_hash`` (``decide-ontwerp.md`` §7.1); verandert een
van die vijf, dan is het een ander experiment en wordt de kandidaat opnieuw
gescoord. Uitkomst: ``probs`` (de genormaliseerde verdeling over de labels),
``label_mass``, ``skipped``. Geen snippet, geen kandidaat, geen prompt: de
schrijver weigert dezelfde velden als het grootboek, en de guardtest legt een
canary in de snippet om dat te bewijzen.

Herkansing
----------
Een kandidaat telt als gescoord zodra er een regel met een verdeling ligt.
Een regel met ``skipped`` telt niet: die kandidaat komt de volgende nacht
opnieuw aan de beurt. Dat is bewust ook zo voor redenen die deterministisch
lijken (``low_label_mass``): de oorzaak zit dan in de opstelling, en na een
correctie wil je de score, niet het spoor van de storing. Groeit het bestand
met overgeslagen regels, dan is dat zelf het signaal.

Fail open, luid
---------------
Draait ``llama-server`` niet, dan wordt er niets geschreven en meldt de stap
dat met een teller en een afwijkende exitcode (de duurste
fout is de stille, ``CLAUDE.md``). De kandidaten blijven staan zolang de findings er zijn en worden de
volgende nacht alsnog gescoord. Wat deze stap nooit doet: de redactie raken,
de wachtrij filteren, of een kandidaat een ``p`` geven — dit is ``raw``, en
een kans is pas een kans na kalibratie (``decide-ontwerp.md`` §6.4).
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shadowlab.review import _PII_FIELDS, REVIEWABLE_STREAMS, batch_stream, pending_items

DECIDE_SCORES_FILENAME = "decide_scores.jsonl"
DEFAULT_SCHEMA = "pii.restlek.v1"

SNIPPET_RADIUS = 30
"""Spiegelt ``SNIPPET_RADIUS`` in de analyselagen: de span begint op
``min(radius, start)`` in de snippet. Dezelfde rekensom als ``_hit_of`` in de
review en ``markeer`` in de backtest."""

MAX_SKIPPED_SHARE = 0.10
"""Boven dit aandeel overgeslagen kandidaten meet de nacht de opstelling, niet
het model — dezelfde grens als in ``scripts/decide_review_backtest.py``."""

REFUSED_FIELDS = frozenset(_PII_FIELDS) | frozenset({"kandidaat", "state", "prompt", "subject"})
"""Velden die nooit in het scorebestand mogen belanden. Het grootboek weigert
brontekst; hier komen de decide()-specifieke namen erbij."""

EXIT_OK = 0
EXIT_UNREACHABLE = 1
EXIT_SETUP_BROKEN = 2

ScoreKey = tuple[str, str, tuple[int, int], str, str, str, str, str]


class ScoreWriteError(ValueError):
    """Een regel met brontekst wordt geweigerd; het bestand is permanent."""


# ------------------------------------------------------------------ bestand


def decide_scores_path(review_dir: Path) -> Path:
    return review_dir / DECIDE_SCORES_FILENAME


def load_scores(path: Path) -> list[dict[str, Any]]:
    """Alle regels, ook de overgeslagen; kapotte regels tellen niet mee."""
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def append_scores(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    """Append-only, en weigert elke regel met een tekstveld. Geeft het aantal terug."""
    materialised = [dict(row) for row in rows]
    for row in materialised:
        refused = sorted(REFUSED_FIELDS & set(row))
        if refused:
            raise ScoreWriteError(
                f"scoreregel bevat brontekstvelden {refused}; het scorebestand is permanent "
                "en mag geen tekst dragen"
            )
    if not materialised:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in materialised:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(materialised)


def score_key(row: Mapping[str, Any]) -> ScoreKey | None:
    span = row.get("span")
    if not isinstance(span, (list, tuple)) or len(span) != 2:
        return None
    try:
        span_t = (int(span[0]), int(span[1]))
    except (TypeError, ValueError):
        return None
    return (
        str(row.get("batch_id") or ""),
        str(row.get("request_id") or ""),
        span_t,
        str(row.get("schema") or ""),
        str(row.get("model") or ""),
        str(row.get("quant") or "").lower(),
        str(row.get("labelset_hash") or ""),
        str(row.get("prompt_hash") or ""),
    )


def scored_keys(rows: Sequence[Mapping[str, Any]]) -> set[ScoreKey]:
    """Sleutels waarvoor een verdeling ligt. Een ``skipped``-regel telt niet."""
    keys: set[ScoreKey] = set()
    for row in rows:
        if row.get("skipped"):
            continue
        if not isinstance(row.get("probs"), dict):
            continue
        key = score_key(row)
        if key is not None:
            keys.add(key)
    return keys


# -------------------------------------------------------------- kandidaten


def collect_candidates(findings_dir: Path, *, batch: str | None = None) -> list[dict[str, Any]]:
    """Residual-kandidaten uit de productiestromen, met of zonder verdict.

    Bewust *niet* alleen de openstaande: de kandidaten die al een oordeel
    hebben zijn precies de kalibratieset, en die moet een score krijgen vóór
    hun snippet verloopt. Redaction-items ("dit is weggehaald, klopt dat?")
    stellen de andere vraag en passen niet op het restlek-schema.
    """
    candidates: list[dict[str, Any]] = []
    summaries = [
        path
        for path in findings_dir.glob("summary-*.json")
        if not path.name.endswith(".pre-stream-backfill")
    ]
    summaries.sort(key=lambda path: path.name)
    for summary_path in summaries:
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        batch_id = str(summary.get("batch_id") or "")
        if not batch_id or (batch and batch not in batch_id):
            continue
        if batch_stream(summary) not in REVIEWABLE_STREAMS:
            continue
        findings_path = findings_dir / f"findings-{batch_id}.jsonl"
        if not findings_path.is_file():
            continue
        findings: list[dict[str, Any]] = []
        for line in findings_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                findings.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        for item in pending_items(findings, [], batch_id=batch_id):
            if item.get("target") == "residual":
                candidates.append(item)
    return candidates


def mark_subject(item: Mapping[str, Any]) -> tuple[str, str] | None:
    """``(state, subject)``: de snippet met de kandidaat tussen « » en de kandidaat zelf.

    ``None`` als de span buiten de snippet valt — dan is er niets om over te
    oordelen en wordt de kandidaat geteld, niet gescoord.
    """
    snippet = str(item.get("snippet") or "")
    span = item.get("span") or [0, 0]
    start, end = int(span[0] or 0), int(span[1] or 0)
    off = min(SNIPPET_RADIUS, start)
    length = max(0, end - start)
    if length == 0 or off + length > len(snippet):
        return None
    subject = snippet[off : off + length]
    if not subject.strip():
        return None
    state = f"{snippet[:off]}«{subject}»{snippet[off + length:]}"
    return state, subject


# ----------------------------------------------------------------- scoren


def score_candidates(
    candidates: Sequence[Mapping[str, Any]],
    *,
    backend: Any,
    schema_id: str = DEFAULT_SCHEMA,
    already: set[ScoreKey] | None = None,
    home: Path | None = None,
    now: datetime | None = None,
    limit: int = 0,
    progress: Any = None,
) -> tuple[list[dict[str, Any]], Counter]:
    """Scoor wat nog geen verdeling heeft; geef regels en tellingen terug.

    Schrijft zelf niets — de aanroeper beslist wat er met de regels gebeurt,
    zodat een storing halverwege geen half bestand oplevert.
    """
    from decide.config import decide_model, decide_quant
    from decide.core import Gate, decide
    from decide.schema import load_schema

    schema = load_schema(schema_id, home=home)
    model, quant = decide_model(), decide_quant()
    already = already or set()
    telling: Counter = Counter()
    rows: list[dict[str, Any]] = []
    attempted = 0

    for item in candidates:
        telling["kandidaten"] += 1
        head = {
            "batch_id": str(item.get("batch_id") or ""),
            "request_id": str(item.get("request_id") or ""),
            "span": [int(item["span"][0]), int(item["span"][1])],
            "schema": schema.id,
            "model": model,
            "quant": quant,
            "labelset_hash": schema.labelset_hash,
            "prompt_hash": schema.prompt_hash,
        }
        key = score_key(head)
        if key in already:
            telling["al gescoord"] += 1
            continue
        marked = mark_subject(item)
        if marked is None:
            telling["kandidaat niet uit snippet te halen"] += 1
            continue
        if limit and attempted >= limit:
            telling["buiten --limit"] += 1
            continue
        attempted += 1

        state, subject = marked
        result = decide(state, [Gate(id="lek", schema=schema_id, subject=subject)],
                        backend=backend, home=home)
        answer = result.answers["lek"]
        stamp = (now or datetime.now(UTC)).isoformat()
        row: dict[str, Any] = {
            "ts": stamp,
            **head,
            "type": item.get("type"),
            "layers": list(item.get("layers") or []),
        }
        if answer.skipped:
            telling["overgeslagen"] += 1
            telling[f"overgeslagen: {answer.skipped}"] += 1
            row.update({"probs": None, "label_mass": None, "skipped": answer.skipped})
        else:
            telling["gescoord"] += 1
            raw = result.report["raw"]["lek"]
            row.update({
                "probs": {label: round(float(p), 6) for label, p in raw.items()},
                "label_mass": result.report.get("label_mass"),
                "skipped": None,
                "ms": result.report.get("ms"),
            })
        rows.append(row)
        if progress is not None:
            progress(attempted)
    return rows, telling


def run(
    findings_dir: Path,
    review_dir: Path,
    *,
    backend: Any = None,
    url: str | None = None,
    schema_id: str = DEFAULT_SCHEMA,
    batch: str | None = None,
    limit: int = 0,
    home: Path | None = None,
    now: datetime | None = None,
    out=print,
) -> int:
    """De nachtstap: verzamelen, scoren, wegschrijven, luid melden."""
    from decide.backend import BackendError, LlamaCppBackend
    from decide.config import decide_model, decide_quant

    if not findings_dir.is_dir():
        out(f"decide-score: findings-map niet gevonden: {findings_dir}")
        return EXIT_SETUP_BROKEN

    candidates = collect_candidates(findings_dir, batch=batch)
    path = decide_scores_path(review_dir)
    already = scored_keys(load_scores(path))
    out(
        f"decide-score: {len(candidates)} residual-kandidaten in {findings_dir}; "
        f"{len(already)} sleutels al gescoord in {path.name} "
        f"(model {decide_model()} {decide_quant()}, schema {schema_id})"
    )
    if not candidates:
        return EXIT_OK

    runner = backend or LlamaCppBackend(base_url=url)
    try:
        runner.health()
    except BackendError as exc:
        # Fail open, luid: niets geschreven, alles blijft staan voor morgen.
        out(f"decide-score: NIET GESCOORD — {exc}")
        out(
            f"  {len(candidates)} kandidaten wachten; ze worden de volgende nacht alsnog "
            "gescoord zolang hun findings er zijn (retentie)."
        )
        return EXIT_UNREACHABLE

    rows, telling = score_candidates(
        candidates, backend=runner, schema_id=schema_id, already=already,
        home=home, now=now, limit=limit,
    )
    written = append_scores(path, rows)

    for key, value in sorted(telling.items(), key=lambda kv: (-kv[1], kv[0])):
        out(f"  {value:5d}  {key}")
    out(f"  {written} regel(s) toegevoegd aan {path}")

    attempted = telling["gescoord"] + telling["overgeslagen"]
    if attempted and telling["overgeslagen"] / attempted > MAX_SKIPPED_SHARE:
        out(
            f"decide-score: MEETOPSTELLING DEUGT NIET — {telling['overgeslagen']} van "
            f"{attempted} kandidaten leverden geen oordeel op. De overgeslagen regels tellen "
            "niet als gescoord en komen morgen terug; draai eerst scripts/decide_smoke.py."
        )
        return EXIT_SETUP_BROKEN
    return EXIT_OK
