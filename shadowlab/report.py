"""
Batch Markdown reports + trend.jsonl for shadowlab analysis results.

Three report sections (design doc):

1. **Canary-recall** — strict + substring redactor-recall, analysis-recall,
   per type and difficulty (schoon / deels / gemist).
2. **Residuals** — non-canary findings for human review, split into
   *2a* (corroborated by two or more layers — the review shortlist) and
   *2b* (everything, with an agreement column). Single-layer runs keep
   one flat table, because agreement says nothing there.
3. **Disagreements** — spans where layers disagree (empty with a single layer).
4. **Redactiebeslissingen** — wat de redactor wegnam, niet wat bleef staan.
   De andere foutrichting: over-redactie van ziektenamen, doseringen,
   briefaanheffen. Ontbreekt als de batch geen ``spans`` droeg.
5. **Gate-ijkpunt** — de laatste ijkrun uit :mod:`shadowlab.gate`: gate-recall en
   vals-positieven per record op een vaste, meegroeiende canary-set. Dit cijfer
   komt *niet* uit deze batch; het staat erbij als referentiepunt, omdat de
   nachtelijke lekken te schaars zijn om er een uitspraak op te bouwen.

Recall with a zero denominator renders as ``n.v.t.`` / JSON ``null``.

Old summaries (pre partial-leak classification) lack ``strict_recall`` /
``injection_counts``; all reads use ``.get()`` so report generation stays
backward compatible.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shadowlab.deploys import (
    EPOCH_AFTER,
    EPOCH_BEFORE,
    EPOCH_MIXED,
    EPOCH_UNKNOWN,
    latest_omslag,
    load_deploys,
    omslag_note_line,
    token_epoch,
)

TREND_FILENAME = "trend.jsonl"
# Aggregaten van de herleidbaarheidsmeting (herleidbaarheidsmeting-ontwerp §3.1).
# Net als trend.jsonl buiten de bewaartermijn: geen dossierinhoud, enig spoor.
REID_FILENAME = "reid.jsonl"

# Om dezelfde reden als de STREAM_*-constanten hieronder letterlijk en niet
# geïmporteerd uit ``shadowlab.gate``: dat pakket trekt presidio, GLiNER en
# Ollama mee, en report.py hoeft niets te laden om Markdown te renderen.
GATE_BENCHMARK_PREFIX = "gate-benchmark-"

# Canary finding kinds are not layer findings (no ``layer`` field).
_CANARY_KINDS = frozenset({"redactor_miss", "redactor_partial"})

# Redactiebeslissingen van de redactor zelf. Die hebben wél een ``layer``,
# maar het is de *redactor*-laag (manifest/regex/ner), niet een
# analysecelaag. Ze horen niet bij residuals of disagreements — dat is de
# andere foutrichting, en meeliften zou over-redactie als lek tonen.
_REDACTION_KIND = "redaction"

# Reviewtabel: genoeg om een patroon te zien, niet de hele nacht.
_REDACTION_REVIEW_LIMIT = 40

# Contextstraal waarmee de analyselagen hun snippets schrijven
# (``shadowlab/analyze/layer_presidio.py``: SNIPPET_RADIUS).
_SNIPPET_RADIUS = 30

# Stroomwaarden zoals ``shadowlab.analyze.pipeline.classify_stream`` ze
# schrijft. Hier als losse letterlijke waarden en niet als import: report.py
# hoeft geen presidio, GLiNER en Ollama te laden om een Markdown-bestand te
# renderen, en dit zijn geserialiseerde veldwaarden — geen gedeelde logica.
STREAM_CANARY = "canary"
STREAM_PRODUCTION = "productie"
STREAM_MIXED = "gemengd"
STREAM_UNKNOWN = "onbekend"

_STREAM_TITLES = {
    STREAM_CANARY: "Canary",
    STREAM_PRODUCTION: "Productie",
    STREAM_MIXED: "Gemengd",
    STREAM_UNKNOWN: "Onbekend",
}

# Wat een residual in deze stroom wáárd is. Hetzelfde getal betekent iets
# volstrekt anders per stroom: 83 residuals in canary-tekst zijn ruis van het
# vangnet op verzonnen zinnen, een handvol in productietekst zijn plekken waar
# mogelijk een echt cliëntgegeven doorheen kwam. Eén zin voorkomt dat de
# verkeerde lijst wordt afgewerkt.
_RESIDUAL_LEAD = {
    STREAM_CANARY: (
        "Deze vondsten staan in **synthetische canary-tekst** — geen echte "
        "persoonsgegevens. Ze zeggen iets over het gedrag van de lagen "
        "(vals-positieven, dubbeltellingen), niet over lekkage naar buiten. "
        "De echte reviewlijst staat in het productierapport van dezelfde nacht."
    ),
    STREAM_PRODUCTION: (
        "Deze vondsten staan in **échte productietekst** — dit is de "
        "reviewlijst: kandidaat-lekken die een mens moet nalopen."
    ),
    STREAM_MIXED: (
        "Deze batch mengt canary-tekst en productietekst. De kolom **bron** "
        "zegt per rij welke van de twee; alleen de productierijen zijn "
        "kandidaat-lekken."
    ),
    STREAM_UNKNOWN: (
        "Deze batch draagt geen bronveld, dus of dit canary-tekst of echte "
        "tekst is valt uit het rapport niet af te leiden. Behandel de lijst "
        "als productie tot het tegendeel blijkt."
    ),
}

_STREAM_DESCRIPTIONS = {
    STREAM_CANARY: "synthetische testgegevens met ground truth",
    STREAM_PRODUCTION: "echte gegevens uit het shadow-log",
    STREAM_MIXED: "canary's én productierecords in dezelfde batch",
    STREAM_UNKNOWN: "geen bronveld op de records van deze batch",
}


def _fmt_recall(value: float | None) -> str:
    if value is None:
        return "n.v.t."
    return f"{value * 100:.1f}%"


def _fmt_record_time(value: Any) -> str:
    """Verwerkingstijd van het record, tot op de minuut.

    Tot op de minuut en niet alleen de dag: een uitrol valt midden op een
    werkdag, dus juist rond de grens is het uur beslissend. ``2026-08-08
    09:44`` ligt vóór een merge van 16:23, en een datumkolom alleen zou dat
    niet laten zien.

    Batches van vóór deze kolom dragen het veld niet; die leveren een lege
    cel op in plaats van een rapport dat niet meer rendert.
    """
    if not value:
        return ""
    return str(value).replace("T", " ")[:16]


def _meervoud(count: int) -> str:
    return "" if count == 1 else "s"


def stream_of(summary: dict[str, Any]) -> str:
    """De stroom van deze batch, met een terugval voor oude samenvattingen.

    Samenvattingen van vóór de stroomkolom dragen ``stream`` niet. Voor die
    batches is één ding nog steeds hard: geïnjecteerde canaries kunnen alleen
    uit de canary-runner komen, dus injecties > 0 betekent canary. Andersom
    geldt het niet — nul injecties bewijst geen productie, want een mislukte
    canary-run levert hetzelfde beeld. Die batches heten daarom ``onbekend``
    in plaats van geraden.
    """
    stream = summary.get("stream")
    if stream in _STREAM_TITLES:
        return str(stream)
    injections = summary.get("injections") or {}
    seen = int(injections.get("total", summary.get("injections_seen", 0)) or 0)
    return STREAM_CANARY if seen else STREAM_UNKNOWN


def stream_header_line(summary: dict[str, Any]) -> str:
    """De ``Stroom:``-regel onder de rapporttitel."""
    stream = stream_of(summary)
    counts = summary.get("stream_counts") or {}
    canary_n = int(counts.get("canary", 0) or 0)
    production_n = int(counts.get("productie", 0) or 0)
    sources = summary.get("sources") or {}

    # Een afgeleid label is niet hetzelfde als een gelezen label, en dat hoort
    # de lezer te zien: bij oude batches komt "canary" uit de injecties, niet
    # uit een bronveld dat er gewoon niet is.
    derived = summary.get("stream") not in _STREAM_TITLES

    if summary.get("stream_backfilled"):
        # Achteraf vastgesteld uit de canary-manifesten, niet uit een bronveld
        # dat de batch zelf droeg. Dat verschil hoort zichtbaar te blijven:
        # het label is een reconstructie, de cijfers eronder zijn metingen.
        detail = "achteraf vastgesteld uit de canary-manifesten"
    elif derived:
        detail = "geanalyseerd vóór de stroomkolom"
        if stream != STREAM_UNKNOWN:
            detail = f"afgeleid uit de injecties, {detail}"
    elif stream == STREAM_MIXED:
        detail = (
            f"{canary_n} canary-record{_meervoud(canary_n)}, "
            f"{production_n} productierecord{_meervoud(production_n)}"
        )
    else:
        n = canary_n if stream == STREAM_CANARY else production_n
        detail = f"{n} record{_meervoud(n)}" if n else ""

    if sources:
        bron = ", ".join(sorted(sources))
        label = "bronnen" if len(sources) > 1 else "bron"
        detail = f"{detail}; {label}: {bron}" if detail else f"{label}: {bron}"

    line = (
        f"Stroom: **{_STREAM_TITLES[stream]}** — "
        f"{_STREAM_DESCRIPTIONS[stream]}"
    )
    return f"{line} ({detail})" if detail else line


_EPOCH_LEAD = {
    EPOCH_BEFORE: (
        "alle records in dit venster zijn vóór dat punt verwerkt; deze batch "
        "hoort bij de reeks ervóór."
    ),
    EPOCH_AFTER: (
        "alle records in dit venster zijn erna verwerkt; deze batch hoort bij "
        "de reeks erná."
    ),
    EPOCH_MIXED: (
        "dit venster loopt over dat punt heen, dus de batch bevat records van "
        "vóór én ná de omslag. Reken hem niet mee in een reeks aan één kant."
    ),
    EPOCH_UNKNOWN: (
        "deze batch draagt geen record-venster, dus aan welke kant de records "
        "vallen is er niet uit af te leiden."
    ),
}


def omslag_header_line(
    summary: dict[str, Any], deploys: list[dict[str, Any]] | None
) -> str | None:
    """De ``Omslag:``-regel, of None wanneer die hier niets verklaart.

    Alleen op batches met productierecords. De aanleiding — een bronapplicatie die de
    cliënt als ``CLIENT`` aanlevert — loopt via ``known_entities``, en de
    canary-runner stuurt die niet mee. Op een canary-rapport zou de regel dus
    elke nacht ruis toevoegen aan een meting die hij niet raakt. Zie
    ``shadowlab/deploys.py``.
    """
    if not deploys or stream_of(summary) == STREAM_CANARY:
        return None
    epoch = token_epoch(summary, deploys)
    if epoch is None:
        return None
    point = latest_omslag(deploys)
    if point is None:
        return None
    # De toelichting alleen waar ze iets verklaart: op een batch die volledig
    # vóór de grens ligt gaat ze over een toekomst die dit rapport niet meet.
    detail = omslag_note_line(point, with_note=epoch in {EPOCH_AFTER, EPOCH_MIXED})
    return f"Omslag: **{epoch}** — {_EPOCH_LEAD[epoch]} {detail}"


def _bron_cell(source: Any, show: bool) -> str:
    """Bronkolom voor de residual-tabellen; leeg wanneer de kolom niet meedoet."""
    if not show:
        return ""
    return f"| {source or ''} "


def _safe_div(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _spans_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return not (a_end <= b_start or a_start >= b_end)


def _is_layer_finding(finding: dict[str, Any]) -> bool:
    """Laag-vondst, dus geen canary-miss en geen redactiebeslissing."""
    kind = finding.get("kind")
    return kind not in _CANARY_KINDS and kind != _REDACTION_KIND


def _mark_redaction_subject(text: str, start: int, end: int) -> str:
    """Zet de beoordeelde redactie tussen » « in zijn eigen snippet.

    Zonder markering is de reviewtabel onbruikbaar zodra er twee redacties
    dicht bij elkaar staan: alle tokens renderen als ``####`` en de rij zegt
    niet wélke ervan de rij is. De reviewer keurt dan het verkeerde token.

    De rekensom volgt ``snippet()``: die knipt op ``start - SNIPPET_RADIUS``,
    dus binnen de snippet begint het onderwerp op ``min(radius, start)``.
    Dezelfde vorm als ``hit_of()`` in ``scripts/shadowlab_inspect_misses.py``,
    zodat het rapport en de reviewtool hetzelfde teken gebruiken.
    """
    if not text or end <= start:
        return text
    offset = min(_SNIPPET_RADIUS, start)
    length = end - start
    if offset + length > len(text):
        return text
    return f"{text[:offset]}»{text[offset:offset + length]}«{text[offset + length:]}"


def _class_count(
    injection_counts: dict[str, Any] | None,
    bucket: str,
    key: str,
    classification: str,
) -> int:
    """Read schoon/deels/gemist for a type or difficulty key; 0 if absent."""
    if not injection_counts:
        return 0
    by = injection_counts.get(bucket) or {}
    row = by.get(key) or {}
    return int(row.get(classification, 0))


def collect_disagreements(
    findings: list[dict[str, Any]], layers: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """Findings unique to one layer (no overlapping span from any other layer).

    Grouped by layer name. Empty dict when fewer than two layers ran.
    Only layer findings count (not canary kinds; must have a ``layer`` field).
    """
    if len(layers) < 2:
        return {}

    layer_findings = [
        f for f in findings if _is_layer_finding(f) and f.get("layer")
    ]
    by_request: dict[str, list[dict[str, Any]]] = {}
    for finding in layer_findings:
        rid = str(finding.get("request_id", ""))
        by_request.setdefault(rid, []).append(finding)

    grouped: dict[str, list[dict[str, Any]]] = {name: [] for name in layers}
    for req_findings in by_request.values():
        for finding in req_findings:
            layer = str(finding.get("layer", ""))
            f_start = int(finding["start"])
            f_end = int(finding["end"])
            has_peer = False
            for other in req_findings:
                if other is finding:
                    continue
                if str(other.get("layer", "")) == layer:
                    continue
                if _spans_overlap(
                    f_start,
                    f_end,
                    int(other["start"]),
                    int(other["end"]),
                ):
                    has_peer = True
                    break
            if not has_peer:
                grouped.setdefault(layer, []).append(finding)

    # Drop empty layer buckets for cleaner rendering.
    return {k: v for k, v in grouped.items() if v}


def cluster_residuals(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Groepeer residuals per request tot clusters van overlappende spans.

    Waarom dit ertoe doet: in één run leverde een lange lijst residuals één
    echt lek op. Dat ene lek was óók de enige vondst waar twee verschillende
    modelfamilies (GLiNER en de LLM) dezelfde span én hetzelfde type zagen.
    Alle andere waren losse vondsten van één laag — familierelaties als
    "moeder", ziektenamen als "ME", of het wóórd "telefonisch". Overeenstemming
    tussen lagen is dus het signaal dat een reviewlijst bruikbaar maakt.

    Elk cluster draagt ``layers`` (hoeveel verschillende lagen de plek zagen)
    en ``shared_types`` (types die door minstens twee lagen genoemd zijn).
    Overlap alléén is zwakker bewijs dan overlap mét hetzelfde type: presidio
    en gliner zaten in diezelfde run allebei op "Artrose stadium ###", maar
    noemden het DATE_TIME respectievelijk LOCATION — en het was geen van beide.
    """
    residuals = [
        f for f in findings if _is_layer_finding(f) and not f.get("canary")
    ]

    by_request: dict[str, list[dict[str, Any]]] = {}
    loose: list[dict[str, Any]] = []
    for finding in residuals:
        # Zonder start/end valt er niets te clusteren; zo'n vondst staat op
        # zichzelf in plaats van de groepering te laten struikelen.
        if finding.get("start") is None or finding.get("end") is None:
            loose.append(finding)
            continue
        by_request.setdefault(str(finding.get("request_id", "")), []).append(finding)

    clusters: list[dict[str, Any]] = []
    for request_id, group in by_request.items():
        # Op startpositie sorteren zodat één doorloop volstaat: een vondst
        # hoort bij het vorige cluster zodra hij overlapt met het bereik dat
        # dat cluster tot nu toe beslaat.
        members: list[list[dict[str, Any]]] = []
        for finding in sorted(group, key=lambda f: (int(f["start"]), int(f["end"]))):
            start, end = int(finding["start"]), int(finding["end"])
            if members and _spans_overlap(
                start, end, members[-1][0]["_start"], members[-1][0]["_end"]
            ):
                bucket = members[-1]
                bucket[0]["_end"] = max(bucket[0]["_end"], end)
                bucket.append(finding)
            else:
                members.append([{"_start": start, "_end": end}, finding])

        for bucket in members:
            span = bucket[0]
            found = bucket[1:]
            layers = sorted({str(f.get("layer", "")) for f in found if f.get("layer")})
            types_per_layer: dict[str, set[str]] = {}
            for f in found:
                types_per_layer.setdefault(str(f.get("type", "")), set()).add(
                    str(f.get("layer", ""))
                )
            shared = sorted(t for t, ls in types_per_layer.items() if len(ls) > 1)
            scores = [f.get("score") for f in found if isinstance(f.get("score"), (int, float))]
            clusters.append(
                {
                    "request_id": request_id,
                    # Eén cluster hoort per definitie bij één request, dus
                    # bij één record met één verwerkingstijd en één bron.
                    "record_timestamp": found[0].get("record_timestamp"),
                    "source": found[0].get("source"),
                    "start": span["_start"],
                    "end": span["_end"],
                    "layers": layers,
                    "types": sorted({str(f.get("type", "")) for f in found}),
                    "shared_types": shared,
                    "max_score": max(scores) if scores else None,
                    "snippet": str(found[0].get("snippet", "")),
                    "findings": found,
                }
            )

    for finding in loose:
        score = finding.get("score")
        clusters.append(
            {
                "request_id": str(finding.get("request_id", "")),
                "record_timestamp": finding.get("record_timestamp"),
                "source": finding.get("source"),
                "start": None,
                "end": None,
                "layers": [str(finding.get("layer", ""))] if finding.get("layer") else [],
                "types": [str(finding.get("type", ""))],
                "shared_types": [],
                "max_score": score if isinstance(score, (int, float)) else None,
                "snippet": str(finding.get("snippet", "")),
                "findings": [finding],
            }
        )

    # Sterkste aanwijzing bovenaan: eerst typeovereenstemming, dan het aantal
    # lagen, dan de score.
    clusters.sort(
        key=lambda c: (
            bool(c["shared_types"]),
            len(c["layers"]),
            c["max_score"] or 0.0,
        ),
        reverse=True,
    )
    return clusters


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def discover_summaries(findings_dir: Path) -> list[Path]:
    if not findings_dir.is_dir():
        return []
    return sorted(findings_dir.glob("summary-*.json"))


def findings_path_for(summary_path: Path, summary: dict[str, Any]) -> Path:
    """Locate the findings JSONL next to a summary (by convention or field)."""
    explicit = summary.get("findings_path")
    if explicit:
        path = Path(str(explicit))
        if path.is_file():
            return path
    batch_id = summary.get("batch_id") or summary_path.stem.removeprefix("summary-")
    return summary_path.parent / f"findings-{batch_id}.jsonl"


def load_trend_batch_ids(trend_path: Path) -> set[str]:
    ids: set[str] = set()
    for row in _load_jsonl(trend_path):
        batch_id = row.get("batch_id")
        if batch_id:
            ids.add(str(batch_id))
    return ids


def _canary_breakdown_lines(
    injections: dict[str, Any],
    injection_counts: dict[str, Any],
    misses: dict[str, Any],
    partials: dict[str, Any],
    catches: dict[str, Any],
) -> list[str]:
    """De drie uitsplitsingen van sectie 1: per type, per moeilijkheid, per laag.

    Apart van ``render_markdown`` zodat de aanroeper ze kan overslaan. In een
    productiebatch staan hier drie tabellen met één streepje en een rij nullen,
    en juist die lege tabellen lieten het rapport eruitzien als een
    canary-rapport waarin niets gemeten was — in plaats van een batch waarin
    niets te meten viel.
    """
    lines: list[str] = [
        "### Per type",
        "",
        "| Type | Injecties | Schoon | Deels | Gemist | Strikte recall | Substring-recall | Analyse-recall |",
        "|---|---:|---:|---:|---:|---|---|---|",
    ]

    all_types = sorted(
        set(injections.get("by_type", {}) or {})
        | set(misses.get("by_type", {}) or {})
        | set(partials.get("by_type", {}) or {})
        | set(catches.get("by_type", {}) or {})
        | set((injection_counts.get("by_type") or {}).keys())
    )
    if not all_types:
        lines.append("| — | 0 | 0 | 0 | 0 | n.v.t. | n.v.t. | n.v.t. |")
    else:
        for pii_type in all_types:
            inj_n = int((injections.get("by_type") or {}).get(pii_type, 0))
            miss_n = _class_count(
                injection_counts, "by_type", pii_type, "missed"
            )
            if not injection_counts:
                miss_n = int((misses.get("by_type") or {}).get(pii_type, 0))
            part_n = _class_count(
                injection_counts, "by_type", pii_type, "partial"
            )
            if not injection_counts:
                part_n = int((partials.get("by_type") or {}).get(pii_type, 0))
            clean_t = _class_count(
                injection_counts, "by_type", pii_type, "clean"
            )
            if not injection_counts:
                clean_t = max(0, inj_n - miss_n - part_n)
            catch_n = int((catches.get("by_type") or {}).get(pii_type, 0))
            strict = _safe_div(clean_t, inj_n) if inj_n else None
            surface = (1.0 - (miss_n / inj_n)) if inj_n else None
            leak_n = miss_n + part_n
            a_rec = _safe_div(catch_n, leak_n)
            lines.append(
                f"| {pii_type} | {inj_n} | {clean_t} | {part_n} | {miss_n} "
                f"| {_fmt_recall(strict)} | {_fmt_recall(surface)} "
                f"| {_fmt_recall(a_rec)} |"
            )

    lines.extend(
        [
            "",
            "### Per moeilijkheid",
            "",
            "| Moeilijkheid | Injecties | Schoon | Deels | Gemist | Strikte recall | Substring-recall | Analyse-recall |",
            "|---|---:|---:|---:|---:|---|---|---|",
        ]
    )
    all_diffs = sorted(
        set(injections.get("by_difficulty", {}) or {})
        | set(misses.get("by_difficulty", {}) or {})
        | set(partials.get("by_difficulty", {}) or {})
        | set(catches.get("by_difficulty", {}) or {})
        | set((injection_counts.get("by_difficulty") or {}).keys())
    )
    if not all_diffs:
        lines.append("| — | 0 | 0 | 0 | 0 | n.v.t. | n.v.t. | n.v.t. |")
    else:
        for difficulty in all_diffs:
            inj_n = int(
                (injections.get("by_difficulty") or {}).get(difficulty, 0)
            )
            miss_n = _class_count(
                injection_counts, "by_difficulty", difficulty, "missed"
            )
            if not injection_counts:
                miss_n = int(
                    (misses.get("by_difficulty") or {}).get(difficulty, 0)
                )
            part_n = _class_count(
                injection_counts, "by_difficulty", difficulty, "partial"
            )
            if not injection_counts:
                part_n = int(
                    (partials.get("by_difficulty") or {}).get(difficulty, 0)
                )
            clean_t = _class_count(
                injection_counts, "by_difficulty", difficulty, "clean"
            )
            if not injection_counts:
                clean_t = max(0, inj_n - miss_n - part_n)
            catch_n = int(
                (catches.get("by_difficulty") or {}).get(difficulty, 0)
            )
            strict = _safe_div(clean_t, inj_n) if inj_n else None
            surface = (1.0 - (miss_n / inj_n)) if inj_n else None
            leak_n = miss_n + part_n
            a_rec = _safe_div(catch_n, leak_n)
            lines.append(
                f"| {difficulty} | {inj_n} | {clean_t} | {part_n} | {miss_n} "
                f"| {_fmt_recall(strict)} | {_fmt_recall(surface)} "
                f"| {_fmt_recall(a_rec)} |"
            )

    lines.extend(
        [
            "",
            "### Vangnet per laag",
            "",
            "| Laag | Treffers op lekken (gemist + deels) |",
            "|---|---:|",
        ]
    )
    by_layer = catches.get("by_layer") or {}
    if not by_layer:
        lines.append("| — | 0 |")
    else:
        for layer_name, count in sorted(by_layer.items()):
            lines.append(f"| {layer_name} | {count} |")
    return lines


_USABILITY_LABELS = {
    "blijft:ok": "tijdlijn ongewijzigd doorgekomen",
    "blijft:kapot": "tijdlijn stukgeredigeerd",
    "gereduceerd:ok": "datum teruggebracht tot het jaar",
    "gereduceerd:niet_gereduceerd": "datum staat er nog (operator niet uitgerold)",
    "gereduceerd:te_veel_weg": "datum en jaartal allebei weg",
}


def _usability_lines(usability: dict[str, Any]) -> list[str]:
    """De andere foutrichting: wat er te veel wégging.

    Shadowlab meet sinds het begin wat er te veel doorheen komt. Voor de
    RAG-keten is een tijdlijn die stukgeredigeerd wordt dezelfde soort
    regressie (``datum-operator-ontwerp.md`` §5). Deze cijfers staan bewust
    apart van de recalltabel: ze hebben een andere noemer en een andere
    betekenis, en bij elkaar optellen zou allebei onleesbaar maken.

    Het onderscheid dat het meest toe doet staat in de laatste twee regels van
    de tabel. "Datum staat er nog" is de verwachte toestand zolang de
    datumoperator niet is uitgerold; "datum en jaartal allebei weg" is een
    echte regressie. Zonder die woorden erbij leest iemand twee getallen die
    er hetzelfde uitzien.
    """
    seen = int(usability.get("seen") or 0)
    if not seen:
        return []
    by_expect = usability.get("by_expect") or {}
    lines = [
        "",
        "### Bruikbaarheid — wat er te veel wégging",
        "",
        f"{seen} canary-waarde(n) met een andere verwachting dan 'weg'. Deze tellen "
        "bewust niet mee in de recallcijfers hierboven: een tijdlijn die ongewijzigd "
        "doorkomt is geen gemiste redactie.",
        "",
        "| uitkomst | aantal |",
        "|---|---:|",
    ]
    for key in sorted(by_expect):
        lines.append(f"| {_USABILITY_LABELS.get(key, key)} | {by_expect[key]} |")
    kapot = int(by_expect.get("blijft:kapot", 0)) + int(by_expect.get("gereduceerd:te_veel_weg", 0))
    if kapot:
        lines += ["", f"**{kapot} keer ging er te veel weg.** Dat is de foutrichting die de "
                      "keten onbruikbaar maakt en die geen enkel recallcijfer laat zien."]
    return lines


def _fmt_ci(bounds: Any) -> str:
    """95%-interval als tekst; de ondergrens is het getal dat telt."""
    if not bounds or len(bounds) != 2:
        return "n.v.t."
    low, high = bounds
    return f"{low * 100:.1f}–{high * 100:.1f}%"


def load_latest_benchmark(report_dir: Path) -> dict[str, Any] | None:
    """Meest recente ``gate-benchmark-*.json`` uit de rapportmap, of None."""
    if not report_dir.is_dir():
        return None
    paths = sorted(report_dir.glob(f"{GATE_BENCHMARK_PREFIX}*.json"))
    for path in reversed(paths):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return None


def _redaction_recognizer_rows(
    findings: list[dict[str, Any]],
    by_recognizer: dict[str, Any],
) -> list[tuple[str, int, str, str]]:
    """Bouw de recognizer-tabel uit findings, met terugval op de samenvatting."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for finding in findings:
        name = str(finding.get("recognizer") or "—")
        grouped.setdefault(name, []).append(finding)

    rows: list[tuple[str, int, str, str]] = []
    if grouped:
        for name, group in grouped.items():
            types = sorted({str(f.get("type") or "") for f in group if f.get("type")})
            scores = [
                float(f["score"])
                for f in group
                if isinstance(f.get("score"), (int, float))
            ]
            if scores:
                score_s = f"{min(scores):.2f}–{max(scores):.2f}"
            else:
                score_s = "—"
            rows.append((name, len(group), ", ".join(types) or "—", score_s))
    else:
        for name, count in by_recognizer.items():
            rows.append((str(name), int(count), "—", "—"))
    rows.sort(key=lambda row: (-row[1], row[0]))
    return rows


def _redaction_omslag_lines(
    summary: dict[str, Any], deploys: list[dict[str, Any]] | None
) -> list[str]:
    """Waarschuwing boven de typetabel, alleen waar het type werkelijk verschuift.

    Bij ``voor`` staat er niets te gebeuren en bij ``onbekend`` valt er niets te
    zeggen; in beide gevallen zou de regel alleen ruis zijn. Bij ``na`` is de
    tabel intern consistent maar niet vergelijkbaar met een ouder rapport, en bij
    ``gemengd`` staat dezelfde rol in deze ene tabel onder twee namen.
    """
    if not deploys or stream_of(summary) == STREAM_CANARY:
        return []
    epoch = token_epoch(summary, deploys)
    if epoch not in {EPOCH_AFTER, EPOCH_MIXED}:
        return []
    point = latest_omslag(deploys) or {}
    mapping = point.get("token_types") or {}
    pairs = ", ".join(f"`{old}` → `{new}`" for old, new in sorted(mapping.items()))
    if epoch == EPOCH_MIXED:
        body = (
            "Deze batch loopt over een omslagpunt heen, dus dezelfde rol staat "
            "in de tabel hieronder onder twee namen"
        )
    else:
        body = (
            "Deze batch ligt ná een omslagpunt, dus de typen hieronder zijn niet "
            "één-op-één te vergelijken met een rapport van vóór die grens"
        )
    return [
        f"**Let op:** {body}"
        + (f" ({pairs})." if pairs else ".")
        + " De kolom *verwerkt* in de reviewtabel zegt per rij aan welke kant "
        "het record valt.",
        "",
    ]


def redaction_section_lines(
    summary: dict[str, Any],
    findings: list[dict[str, Any]],
    deploys: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Sectie 4: wat de redactor wegnam — de foutrichting die tot nu toe onzichtbaar was.

    Residuals meten wat er bleef staan. Deze sectie meet het omgekeerde:
    een ziektenaam of briefaanhef die geen PII was maar wél is vervangen.
    In canary-tekst is dat niet te beoordelen (de tekst is verzonnen),
    dus de reviewtabel blijft daar weg.
    """
    redactions = summary.get("redactions") or {}
    redaction_findings = [
        f for f in findings if f.get("kind") == _REDACTION_KIND
    ]
    total = int(redactions.get("total", len(redaction_findings)) or 0)
    unaligned = int(redactions.get("unaligned_records", 0) or 0)
    stream = stream_of(summary)

    lines = [
        "",
        "## 4. Redactiebeslissingen",
        "",
        "Dit is de andere foutrichting: niet wat er bleef staan, maar wat de "
        "redactor heeft weggehaald.",
        "",
        *_redaction_omslag_lines(summary, deploys),
    ]

    if total == 0 and not redaction_findings:
        lines.append("Geen redactiebeslissingen in deze batch.")
    else:
        rows = _redaction_recognizer_rows(
            redaction_findings, redactions.get("by_recognizer") or {}
        )
        lines.extend(
            [
                "| recognizer | aantal | typen | score min–max |",
                "|---|---:|---|---|",
            ]
        )
        if rows:
            for name, count, types, score_s in rows:
                lines.append(f"| {name} | {count} | {types} | {score_s} |")
        else:
            lines.append("| — | 0 | — | — |")

        lines.extend(["", "### Review", ""])
        if stream == STREAM_CANARY:
            lines.append(
                "In canary-tekst is over-redactie niet te beoordelen — de tekst "
                "is verzonnen. De reviewtabel staat in het productierapport van "
                "dezelfde nacht."
            )
        else:
            review_rows = redaction_findings
            if stream == STREAM_MIXED:
                review_rows = [f for f in review_rows if not f.get("canary")]
            # Laagste score eerst: die zijn de verdachte over-redacties.
            review_rows = sorted(
                review_rows,
                key=lambda f: (
                    float(f["score"])
                    if isinstance(f.get("score"), (int, float))
                    else 0.0,
                    str(f.get("request_id", "")),
                ),
            )
            shown = review_rows[:_REDACTION_REVIEW_LIMIT]
            hidden = len(review_rows) - len(shown)
            if not shown:
                lines.append("_Geen redacties om te reviewen in deze stroom._")
            else:
                lines.extend(
                    [
                        "| request_id | verwerkt | type | laag | recognizer | score | snippet |",
                        "|---|---|---|---|---|---:|---|",
                    ]
                )
                for finding in shown:
                    snippet = _mark_redaction_subject(
                        str(finding.get("snippet", "")),
                        int(finding.get("token_start", 0) or 0),
                        int(finding.get("token_end", 0) or 0),
                    )
                    snippet = snippet.replace("|", "\\|").replace("\n", " ")
                    score = finding.get("score")
                    score_s = (
                        f"{score:.2f}" if isinstance(score, (int, float)) else ""
                    )
                    lines.append(
                        f"| {finding.get('request_id', '')} "
                        f"| {_fmt_record_time(finding.get('record_timestamp'))} "
                        f"| {finding.get('type', '')} "
                        f"| {finding.get('layer', '')} "
                        f"| {finding.get('recognizer', '')} "
                        f"| {score_s} "
                        f"| `{snippet}` |"
                    )
                if hidden:
                    lines.extend(
                        [
                            "",
                            f"_… en nog {hidden} redactie"
                            f"{'s' if hidden != 1 else ''} niet getoond._",
                        ]
                    )

    if unaligned:
        lines.extend(
            [
                "",
                f"**Let op:** {unaligned} record{_meervoud(unaligned)} had"
                f"{'den' if unaligned != 1 else ''} een aantal tokens dat niet "
                "overeenkwam met het aantal spans. Die zijn niet uitgelijnd: "
                "een stille verkeerde toewijzing is precies het soort fout dat "
                "dit project zoekt.",
            ]
        )
    return lines


def gate_section_lines(
    benchmark: dict[str, Any] | None, batch_layers: list[str]
) -> list[str]:
    """Sectie 5: het gate-ijkpunt, of een expliciete melding dat het ontbreekt.

    Waarom hier en niet in een eigen bestand: wie 's ochtends het nachtrapport
    opent, ziet daar de recall van de *redactor*. De vraag die daarop volgt is
    altijd "en als er dan iets doorheen komt, pikken we dat er dan uit?" —
    dat antwoord hoort in hetzelfde document te staan, met de datum erbij
    zodat niemand een oud ijkpunt voor een verse meting aanziet.
    """
    lines = ["", "## 5. Gate-ijkpunt", ""]
    if not benchmark:
        lines.append(
            "Nog geen ijkrun beschikbaar. Dit rapport meet de redactor; of de "
            "controle-laag een lek er betrouwbaar uitpikt, is hier dus niet uit "
            "af te lezen. Draai `shadowlab gate-bench` om het ijkpunt te zetten "
            "(en `shadowlab gate-build` om de ijkset te vullen)."
        )
        return lines

    stack = benchmark.get("stack") or {}
    per_layer = benchmark.get("per_layer") or {}
    bench_layers = benchmark.get("layers") or []
    evidence = benchmark.get("evidence") or {}
    ran = _fmt_record_time(benchmark.get("timestamp"))

    lines.extend(
        [
            "Gemeten op de vaste ijkset, **niet op deze batch** — de nachtelijke "
            "lekken zijn te schaars voor een uitspraak, dus de gate wordt tegen "
            "een meegroeiend corpus met bekende residuals gehouden.",
            "",
            f"Laatste ijkrun: {ran} · lagen: "
            f"{', '.join(bench_layers) if bench_layers else '(geen)'} · "
            f"{benchmark.get('fixtures', 0)} fixtures "
            f"({stack.get('hard', 0)} hard, {stack.get('clean', 0)} schoon)",
            "",
            "- **Gate-recall** = hard-records waarin een laag het bekende "
            "residual raakte / hard-records. Dit is de detectiekans per zaak.",
            "- **Doorzet-recall** = hard-records waarin een laag *iets* vond / "
            "hard-records. Zo'n zaak gaat naar een mens, ook als de vondst naast "
            "het residual valt.",
            "- **Vals-positief** = schone records met een vondst / beoordeelde "
            "schone records. De prijs van de gate, uitgedrukt in zaken die "
            "onnodig naar een mens gaan.",
            "",
            "| Gate | Gate-recall | 95%-interval | Doorzet-recall | Vals-positief |",
            "|---|---:|---:|---:|---:|",
            f"| **stapel ({', '.join(bench_layers)})** "
            f"| {_fmt_recall(stack.get('gate_recall'))} "
            f"| {_fmt_ci(stack.get('gate_recall_ci'))} "
            f"| {_fmt_recall(stack.get('routing_recall'))} "
            f"| {_fmt_recall(stack.get('false_positive_rate'))} |",
        ]
    )
    for name in bench_layers if len(bench_layers) > 1 else []:
        bucket = per_layer.get(name) or {}
        lines.append(
            f"| {name} alleen "
            f"| {_fmt_recall(bucket.get('gate_recall'))} "
            f"| {_fmt_ci(bucket.get('gate_recall_ci'))} "
            f"| {_fmt_recall(bucket.get('routing_recall'))} "
            f"| {_fmt_recall(bucket.get('false_positive_rate'))} |"
        )

    # De draagkrachtregel. Een percentage zonder aantal nodigt uit tot de
    # conclusie "dus het werkt"; dit is het aantal dat daarvoor nog ontbreekt.
    needed = int(evidence.get("trials_needed", 0) or 0)
    have = int(evidence.get("trials_have", 0) or 0)
    target = float(evidence.get("target_miss_rate", 0) or 0)
    lines.extend(["", "### Draagkracht", ""])
    if evidence.get("clean_sweep") and needed:
        short = int(evidence.get("trials_short", 0) or 0)
        if short:
            lines.append(
                f"Nul missers op {have} hard-record{_meervoud(have)}. "
                "Om een miskans van ten "
                f"hoogste {target * 100:.2f}% te onderbouwen (95%, regel van drie) "
                f"zijn er {needed} nodig — er ontbreken er nog **{short}**. "
                "Tot die tijd is de eerlijke uitspraak de ondergrens van het "
                "interval hierboven, niet 100%."
            )
        else:
            lines.append(
                f"Nul missers op {have} hard-record{_meervoud(have)}; dat draagt "
                f"een miskans van ten hoogste {target * 100:.2f}% "
                "(95%, regel van drie)."
            )
    else:
        lines.append(
            f"{stack.get('detected', 0)} van {have} hard-record"
            f"{_meervoud(have)} gedetecteerd. "
            "Zolang er missers zijn, is het interval hierboven de uitspraak — "
            "niet het puntgetal."
        )

    degraded = int(stack.get("hard_degraded", 0) or 0) + int(
        stack.get("clean_degraded", 0) or 0
    )
    if degraded:
        lines.extend(
            [
                "",
                f"**Let op:** op {degraded} fixture(s) liep minstens één laag "
                "stuk (time-out of onparseerbaar antwoord). Zo'n record oogt "
                "schoon omdat er niet naar gekeken is. In het harde corpus telt "
                "dat als misser; in het schone valt het buiten de noemer.",
            ]
        )

    missed_by_type = benchmark.get("missed_by_type") or {}
    if missed_by_type:
        lines.extend(
            [
                "",
                "### Wat de gate liet lopen",
                "",
                "| type | gemiste residuals |",
                "|---|---:|",
            ]
        )
        for type_name, count in sorted(
            missed_by_type.items(), key=lambda kv: (-kv[1], kv[0])
        ):
            lines.append(f"| {type_name} | {count} |")

    if bench_layers and batch_layers and set(bench_layers) != set(batch_layers):
        lines.extend(
            [
                "",
                f"**Het ijkpunt draaide met andere lagen dan deze batch** "
                f"({', '.join(bench_layers)} tegenover {', '.join(batch_layers)}). "
                "De cijfers hierboven gelden dus niet één-op-één voor de "
                "vondsten in dit rapport.",
            ]
        )
    return lines


def review_section_lines(
    summary: dict[str, Any],
    findings: list[dict[str, Any]],
    verdicts: list[dict[str, Any]] | None,
) -> list[str]:
    """Sectie 6: wat het menselijke oordeel van deze batch heeft gemaakt.

    Zonder deze sectie eindigt de reviewlus in een bestand dat niemand opent.
    Het rapport meldde tot nu toe alleen ``residual_count`` — en na de eerste
    ronde bleek veruit het meeste vals alarm. Dat getal stond
    dus een orde van grootte te hoog en niets liet dat zien.
    """
    from shadowlab.review import batch_review_state, heuristic_agreement, precision_summary

    lines = ["", "## 6. Reviewstand", ""]
    if not verdicts:
        lines.append(
            "Nog geen oordelen vastgelegd. De residuals hierboven zijn "
            "kandidaten, geen bevestigde lekken — zolang niemand ze naloopt "
            "blijft `residual_count` een teller zonder betekenis. "
            "Draai `~/shadowlab/run_review.sh` om de lus te starten."
        )
        return lines

    batch_id = str(summary.get("batch_id") or "")
    state = batch_review_state(findings, verdicts, batch_id=batch_id)
    overall = precision_summary(verdicts)
    heuristic = heuristic_agreement(verdicts)
    in_scope = overall.get("in_scope") or {}

    lines.extend(
        [
            f"Deze batch: **{state['judged']} van {state['reviewable']}** "
            f"beoordeelbare vondsten nagelopen"
            + (f", {state['open']} open." if state["open"] else "."),
            "",
            "| uitkomst | aantal |",
            "|---|---:|",
            f"| bevestigd lek | {state['lek']} |",
            f"| vals alarm | {state['vals_alarm']} |",
            f"| onduidelijk | {state['onduidelijk']} |",
            f"| record schoon | {state['record_schoon']} |",
            "",
            "### Over alle batches heen",
            "",
            f"- **Precisie binnen redactie-scope**: "
            f"{_fmt_recall(in_scope.get('precision'))} "
            f"({in_scope.get('lek', 0)} lek / "
            f"{in_scope.get('lek', 0) + in_scope.get('vals_alarm', 0)} beoordeeld). "
            "Alleen typen die de redactor hoort weg te nemen; een \"lek\" op "
            "LOCATION of DATE_TIME is geen gemiste redactie.",
        ]
    )

    predicted = int(heuristic.get("predicted_fp", 0) or 0)
    if predicted:
        hidden = int(heuristic.get("hidden_leak", 0) or 0)
        bleek = "bleek er" if hidden == 1 else "bleken er"
        lines.append(
            f"- **Ruisfilter**: van {predicted} vondsten die `fp_reason()` als "
            f"vals alarm voorspelde, {bleek} **{hidden}** toch een echt lek "
            f"({_fmt_recall(heuristic.get('hidden_leak_rate'))} van de besliste "
            "voorspellingen). Dat filter bepaalt wat een reviewer te zien "
            "krijgt; dit is de enige controle erop."
        )

    over = overall.get("over_redaction") or {}
    beoordeeld = int(over.get("lek", 0) or 0) + int(over.get("vals_alarm", 0) or 0)
    artefact = int(over.get("artefact", 0) or 0)
    artefact_zin = (
        f" Daarnaast {artefact} artefact(en): een laag die een `###`-masker "
        "opnieuw als entiteit las — geen beslissing van de redactor, niet meegeteld."
        if artefact
        else ""
    )
    if beoordeeld:
        lines.append(
            f"- **Over-redactie**: {over.get('vals_alarm', 0)} van {beoordeeld} "
            f"beoordeelde redacties was onterecht "
            f"({_fmt_recall(over.get('rate'))}).{artefact_zin}"
        )
    elif artefact:
        lines.append(f"- **Over-redactie**: nog geen echte redactie beoordeeld.{artefact_zin}")
    else:
        lines.append(
            "- **Over-redactie**: nog niets beoordeeld. Die items ontstaan bij "
            "`analyze` (sectie 4) en verschijnen daarna in dezelfde reviewlus."
        )
    return lines


def render_markdown(
    summary: dict[str, Any],
    findings: list[dict[str, Any]],
    benchmark: dict[str, Any] | None = None,
    verdicts: list[dict[str, Any]] | None = None,
    deploys: list[dict[str, Any]] | None = None,
) -> str:
    """Build the Markdown report for one batch.

    ``benchmark`` is de laatste gate-ijkrun; None laat sectie 5 staan met een
    expliciete melding dat het ijkpunt ontbreekt. Bewust geen stille weglating:
    een rapport zonder die sectie leest als een rapport waarin de vraag niet
    bestaat.

    ``deploys`` is het uitrolregister. Ontbreekt het, dan blijft de omslagregel
    weg: er is dan geen grens om tegen af te zetten, en een lege bewering is
    hier erger dan geen bewering.
    """
    omslag_line = omslag_header_line(summary, deploys)
    batch_id = summary.get("batch_id", "?")
    timestamp = summary.get("timestamp", "")
    entries = summary.get("entries", 0)
    injections = summary.get("injections") or {
        "total": summary.get("injections_seen", 0),
        "by_type": {},
        "by_difficulty": {},
    }
    injection_counts = summary.get("injection_counts") or {}
    misses = summary.get("redactor_misses") or {
        "total": 0,
        "by_type": {},
        "by_difficulty": {},
    }
    partials = summary.get("redactor_partials") or {
        "total": 0,
        "by_type": {},
        "by_difficulty": {},
    }
    catches = summary.get("layer_catches") or {
        "total": 0,
        "by_layer": {},
        "by_type": {},
        "by_difficulty": {},
    }
    layers = summary.get("layers") or []
    residual_count = summary.get("residual_count", 0)
    record_window = summary.get("record_window") or {}
    window_first = _fmt_record_time(record_window.get("first"))
    window_last = _fmt_record_time(record_window.get("last"))

    # Dual recall: strict is the headline; surface/substring is continuity.
    # Old batches only have redactor_recall (= surface semantics).
    surface_recall = summary.get("surface_recall")
    if surface_recall is None:
        surface_recall = summary.get("redactor_recall")
    strict_recall = summary.get("strict_recall")
    analysis_recall = summary.get("analysis_recall")

    total_inj = int(injections.get("total", summary.get("injections_seen", 0)) or 0)
    clean_n = int(
        injection_counts.get("clean", injections.get("clean", 0)) or 0
    )
    partial_n = int(
        injection_counts.get(
            "partial",
            partials.get("total", injections.get("partial", 0)),
        )
        or 0
    )
    missed_n = int(
        injection_counts.get(
            "missed",
            misses.get("total", injections.get("missed", 0)),
        )
        or 0
    )
    # Old summaries without partial classification: clean ≈ total − missed.
    if not injection_counts and total_inj and strict_recall is None:
        clean_n = max(0, total_inj - missed_n)
        partial_n = 0

    stream = stream_of(summary)
    lines: list[str] = [
        f"# Shadowlab-rapport: {batch_id} ({_STREAM_TITLES[stream].lower()})",
        "",
        # Bovenaan en niet onderin: dit bepaalt wat élk getal eronder betekent.
        # Twee batches per nacht, dertig seconden uit elkaar geschreven, en tot
        # deze regel was het verschil alleen te raden aan een lege recallkolom.
        stream_header_line(summary),
        # Direct onder de stroom en om dezelfde reden: dit bepaalt niet wat een
        # getal betekent maar wáármee het vergelijkbaar is.
        *([omslag_line] if omslag_line else []),
        f"Gegenereerd: {timestamp}",
        f"Entries geanalyseerd: {entries}",
        f"Lagen: {', '.join(layers) if layers else '(geen)'}",
        *(
            [f"Door de redactor verwerkt: {window_first} .. {window_last}"]
            if window_first and window_last
            else []
        ),
        "",
        "## 1. Canary-recall",
        "",
        "Metriekdefinities (zie ontwerp):",
        "",
        "- **Strikte recall (volledig schoon)** = volledig schone injecties / geïnjecteerde canaries.",
        "- **Substring-recall (oude definitie)** = 1 − (volledige surface nog aanwezig / injecties).",
        "- **Analyse-recall** (vangnet) = door lagen gevangen lekken (gemist + deels) / lekken.",
        "",
        "Deels = heuristiek op woordfragmenten ≥4 tekens (tussenvoegsels/stopwoorden "
        "uitgesloten, alleen hele-woord-match); dit is een **bovengrens** van "
        "werkelijke lekkage.",
        "",
        "| Metriek | Waarde |",
        "|---|---|",
        f"| Geïnjecteerde canaries | {total_inj} |",
        f"| Schoon | {clean_n} |",
        f"| Deels lek | {partial_n} |",
        f"| Volledig gemist | {missed_n} |",
        f"| Vangnet-treffers | {catches.get('total', 0)} |",
        f"| **Strikte recall (volledig schoon)** | {_fmt_recall(strict_recall)} |",
        f"| Substring-recall (oude definitie) | {_fmt_recall(surface_recall)} |",
        f"| **Analyse-recall** | {_fmt_recall(analysis_recall)} |",
        "",
    ]

    if total_inj:
        lines.extend(
            _canary_breakdown_lines(
                injections, injection_counts, misses, partials, catches
            )
        )
    else:
        lines.append(
            "Deze batch bevat geen canaries, dus hier valt geen recall te meten. "
            "Het recallcijfer over dezelfde nacht staat in het canary-rapport; "
            "alles hieronder gaat over de tekst van deze batch zelf."
        )

    lines.extend(_usability_lines(summary.get("usability") or {}))

    residuals = [
        f for f in findings if _is_layer_finding(f) and not f.get("canary")
    ]
    lines.extend(
        [
            "",
            "## 2. Residuals",
            "",
            f"Niet-canary vondsten: **{residual_count}**.",
            "",
            _RESIDUAL_LEAD[stream],
            "",
        ]
    )
    if not residuals:
        lines.append("_Geen residuals in deze batch._")
    else:
        # Een bronkolom die in elke rij hetzelfde zegt, is ruis in een tabel die
        # al zeven kolommen breed is. Alleen bij een gemengde batch draagt hij
        # informatie — daar staat per rij of het om verzonnen of om echte tekst
        # gaat.
        show_source = stream == STREAM_MIXED
        bron_head = " bron |" if show_source else ""
        bron_sep = "---|" if show_source else ""
        clusters = cluster_residuals(findings)
        corroborated = [c for c in clusters if len(c["layers"]) > 1]
        agreement = {
            id(f): (len(c["layers"]), bool(c["shared_types"]))
            for c in clusters
            for f in c["findings"]
        }

        if len(layers) > 1:
            lines.extend(
                [
                    "### 2a. Bevestigd door meerdere lagen",
                    "",
                    "Plekken die minstens twee lagen onafhankelijk zagen — begin hier "
                    "met reviewen. Losse vondsten van één laag zijn overwegend "
                    "familierelaties, ziektenamen en briefwendingen; overeenstemming "
                    "tussen lagen onderscheidt daar een echt lek van.",
                    "",
                ]
            )
            if not corroborated:
                lines.extend(["_Geen enkele plek werd door meer dan één laag gezien._", ""])
            else:
                lines.extend(
                    [
                        f"| request_id | verwerkt |{bron_head} lagen | zelfde type | type(s) | hoogste score | snippet |",
                        f"|---|---|{bron_sep}---|---|---|---:|---|",
                    ]
                )
                for cluster in corroborated:
                    snippet = (
                        str(cluster["snippet"]).replace("|", "\\|").replace("\n", " ")
                    )
                    score = cluster["max_score"]
                    score_s = f"{score:.2f}" if isinstance(score, (int, float)) else ""
                    shared_types = cluster["shared_types"]
                    shared = ", ".join(shared_types) if shared_types else "nee"
                    lines.append(
                        f"| {cluster['request_id']} "
                        f"| {_fmt_record_time(cluster.get('record_timestamp'))} "
                        f"{_bron_cell(cluster.get('source'), show_source)}"
                        f"| {', '.join(cluster['layers'])} "
                        f"| {shared} "
                        f"| {', '.join(cluster['types'])} "
                        f"| {score_s} "
                        f"| `{snippet}` |"
                    )
                lines.append("")

            lines.extend(["### 2b. Alle residuals", ""])

        lines.extend(
            [
                f"| request_id | verwerkt |{bron_head} laag | type | score | lagen op deze plek | snippet |",
                f"|---|---|{bron_sep}---|---|---:|---:|---|",
            ]
        )
        for finding in residuals:
            snippet = str(finding.get("snippet", "")).replace("|", "\\|").replace("\n", " ")
            score = finding.get("score")
            score_s = f"{score:.2f}" if isinstance(score, (int, float)) else ""
            layer_count, same_type = agreement.get(id(finding), (1, False))
            mark = f"{layer_count}" + (" (zelfde type)" if same_type else "")
            lines.append(
                f"| {finding.get('request_id', '')} "
                f"| {_fmt_record_time(finding.get('record_timestamp'))} "
                f"{_bron_cell(finding.get('source'), show_source)}"
                f"| {finding.get('layer', '')} "
                f"| {finding.get('type', '')} "
                f"| {score_s} "
                f"| {mark} "
                f"| `{snippet}` |"
            )

    lines.extend(
        [
            "",
            "## 3. Disagreements",
            "",
        ]
    )
    if len(layers) <= 1:
        lines.append(
            "Met één analysecelaag zijn er geen meningsverschillen tussen lagen. "
            "Zodra laag B (GLiNER) en/of C (Ollama) meedraaien, verschijnen hier "
            "spans die de ene laag wel en de andere niet zag — de nuttigste "
            "review-steekproef."
        )
    else:
        disagreements = collect_disagreements(findings, list(layers))
        lines.append(
            "Spans die precies één van de actieve lagen zag (geen overlap met "
            f"een vondst van een andere laag). Actieve lagen: {', '.join(layers)}."
        )
        lines.append("")
        if not disagreements:
            lines.append(
                "_Geen disagreements: elke vondst overlapt met minstens één "
                "andere laag._"
            )
        else:
            for layer_name in layers:
                layer_rows = disagreements.get(layer_name) or []
                if not layer_rows:
                    continue
                lines.extend(
                    [
                        f"### {layer_name}",
                        "",
                        "| request_id | type | score | snippet |",
                        "|---|---|---:|---|",
                    ]
                )
                for finding in layer_rows:
                    snip = (
                        str(finding.get("snippet", ""))
                        .replace("|", "\\|")
                        .replace("\n", " ")
                    )
                    score = finding.get("score")
                    score_s = (
                        f"{score:.2f}" if isinstance(score, (int, float)) else ""
                    )
                    lines.append(
                        f"| {finding.get('request_id', '')} "
                        f"| {finding.get('type', '')} "
                        f"| {score_s} "
                        f"| `{snip}` |"
                    )
                lines.append("")

    lines.extend(redaction_section_lines(summary, findings, deploys))
    lines.extend(gate_section_lines(benchmark, list(layers)))
    lines.extend(review_section_lines(summary, findings, verdicts))

    lines.append("")
    return "\n".join(lines)


def trend_row(
    summary: dict[str, Any], deploys: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    # redactor_recall stays surface-semantics for historical trend continuity;
    # strict_recall is nullable for batches analyzed before partial classification.
    #
    # ``timestamp`` is wanneer *wij* analyseerden; ``record_first/last`` is
    # wanneer de redactor de records verwerkte. Voor een trendlijn is het
    # tweede de juiste x-as: alleen dat zegt welke versie van de redactor
    # gemeten is. Beide staan er, zodat een oude rij niet hoeft te raden.
    #
    # ``stream`` hoort hier om dezelfde reden als in de rapportkop: zonder dat
    # veld tekent een trendgrafiek de 83 residuals uit canary-tekst en de paar uit
    # productietekst in één lijn, en dan lijkt de nacht waarin de canary-run
    # 300 records injecteerde een uitbraak van lekken. Oude rijen dragen het
    # veld niet; ``stream_of`` leidt het af waar dat hard kan en zegt anders
    # eerlijk "onbekend".
    record_window = summary.get("record_window") or {}
    stream_counts = summary.get("stream_counts") or {}
    row: dict[str, Any] = {
        "batch_id": summary.get("batch_id"),
        "timestamp": summary.get("timestamp") or datetime.now(UTC).isoformat(),
        "record_first": record_window.get("first"),
        "record_last": record_window.get("last"),
        "entries": summary.get("entries", 0),
        "stream": stream_of(summary),
        "canary_records": stream_counts.get("canary"),
        "production_records": stream_counts.get("productie"),
        "redactor_recall": summary.get("redactor_recall"),
        "surface_recall": summary.get(
            "surface_recall", summary.get("redactor_recall")
        ),
        "template_sets": summary.get("template_sets") or {},
        "strict_recall": summary.get("strict_recall"),
        "analysis_recall": summary.get("analysis_recall"),
        "residual_count": summary.get("residual_count", 0),
    }
    # Injectietellingen horen in trend.jsonl omdat dat het enige meetmateriaal
    # is dat de bewaartermijn overleeft (shadowlab/retention.py). Zonder teller
    # en noemer is een periode-recall mét CI niet te reconstrueren zodra de
    # summaries geprund zijn — precies wat de perioderapportage nodig heeft.
    # Alleen wegschrijven als er canary's in de batch zaten; een productiebatch
    # krijgt geen sleutel met nullen die als "gemeten" te lezen is.
    injections = summary.get("injections") or {}
    if injections.get("total"):
        row["injections"] = {
            "total": injections.get("total", 0),
            "clean": injections.get("clean", 0),
            "partial": injections.get("partial", 0),
            "missed": injections.get("missed", 0),
        }
    # Bruikbaarheid staat náást de recallcijfers, niet erin: het is de andere
    # foutrichting (datum-operator-ontwerp.md §5). Alleen wegschrijven als er
    # canary's van die soort in de batch zaten, zodat rijen van vóór v5 geen
    # sleutel met een nul krijgen die als "gemeten en goed" te lezen is.
    usability = summary.get("usability") or {}
    if usability.get("seen"):
        row["usability_seen"] = usability["seen"]
        row["usability_by_expect"] = usability.get("by_expect") or {}
    # Alleen aanwezig op regels die de backfill heeft aangeraakt. Afwezig
    # betekent "stroom uit het bronveld gelezen" — de normale gang van zaken,
    # en die hoeft geen sleutel met ``null`` in elke toekomstige regel.
    if summary.get("stream_backfilled"):
        row["stream_backfilled"] = True
    # ``token_epoch`` staat hier en niet alleen in het register, omdat
    # ``trend.jsonl`` het enige meetmateriaal is dat de bewaartermijn overleeft
    # (``shadowlab/retention.py``). Een epoch die alleen uit het register te
    # reconstrueren is, is na een ``prune`` alleen nog navraagbaar zolang reeks
    # en register bij elkaar blijven — precies het gat dat het gate-ijkpunt als
    # grootste tekort in de boekhouding noemt.
    #
    # Afwezig betekent "er is geen omslagpunt", net zoals bij
    # ``stream_backfilled``. Prijs van deze keuze: een omslagregel die achteraf
    # wordt toegevoegd raakt bestaande rijen niet — die moeten opnieuw met
    # ``report --force``.
    epoch = token_epoch(summary, deploys or [])
    if epoch is not None:
        row["token_epoch"] = epoch
    return row


def write_batch_report(
    summary: dict[str, Any],
    findings: list[dict[str, Any]],
    report_dir: Path,
    benchmark: dict[str, Any] | None = None,
    verdicts: list[dict[str, Any]] | None = None,
    deploys: list[dict[str, Any]] | None = None,
) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    batch_id = summary.get("batch_id", "unknown")
    path = report_dir / f"report-{batch_id}.md"
    path.write_text(
        render_markdown(summary, findings, benchmark, verdicts, deploys),
        encoding="utf-8",
    )
    return path


def append_trend(
    summary: dict[str, Any],
    report_dir: Path,
    *,
    force: bool = False,
    existing_ids: set[str] | None = None,
    deploys: list[dict[str, Any]] | None = None,
) -> bool:
    """Append one trend line. Returns True if written, False if skipped."""
    report_dir.mkdir(parents=True, exist_ok=True)
    trend_path = report_dir / TREND_FILENAME
    batch_id = str(summary.get("batch_id", ""))
    if existing_ids is None:
        existing_ids = load_trend_batch_ids(trend_path)
    if batch_id in existing_ids and not force:
        return False
    if batch_id in existing_ids and force:
        # Rewrite trend without this batch, then append the fresh row.
        rows = [r for r in _load_jsonl(trend_path) if r.get("batch_id") != batch_id]
        with trend_path.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.write(
                json.dumps(trend_row(summary, deploys), ensure_ascii=False) + "\n"
            )
        existing_ids.discard(batch_id)
        existing_ids.add(batch_id)
        return True
    with trend_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(trend_row(summary, deploys), ensure_ascii=False) + "\n")
    existing_ids.add(batch_id)
    return True


def generate_reports(
    findings_dir: Path,
    report_dir: Path,
    *,
    force: bool = False,
    review_dir: Path | None = None,
    deploys_path: Path | None = None,
) -> dict[str, Any]:
    """Write Markdown + trend rows for every summary under ``findings_dir``."""
    summary_paths = discover_summaries(findings_dir)
    trend_path = report_dir / TREND_FILENAME
    existing_ids = load_trend_batch_ids(trend_path)
    # Eén keer lezen, net als het ijkpunt: het uitrolregister is voor elke
    # batch hetzelfde bestand.
    deploys = load_deploys(deploys_path)
    # Eén keer lezen, niet per batch: elke nacht herschrijft deze stap álle
    # rapporten, en het ijkpunt is voor allemaal hetzelfde.
    benchmark = load_latest_benchmark(report_dir)
    # Eén keer lezen, net als het ijkpunt: het grootboek is voor elke batch
    # hetzelfde bestand.
    verdicts: list[dict[str, Any]] = []
    if review_dir is not None:
        from shadowlab.review import load_verdicts, verdicts_path

        verdicts = load_verdicts(verdicts_path(review_dir))
    written_reports: list[str] = []
    trend_appended = 0
    trend_skipped = 0

    for summary_path in summary_paths:
        summary = _load_json(summary_path)
        findings = _load_jsonl(findings_path_for(summary_path, summary))
        report_path = write_batch_report(
            summary, findings, report_dir, benchmark, verdicts, deploys
        )
        written_reports.append(str(report_path))
        if append_trend(
            summary,
            report_dir,
            force=force,
            existing_ids=existing_ids,
            deploys=deploys,
        ):
            trend_appended += 1
        else:
            trend_skipped += 1

    return {
        "reports": written_reports,
        "trend_appended": trend_appended,
        "trend_skipped": trend_skipped,
        "batches": len(summary_paths),
        "benchmark": benchmark.get("timestamp") if benchmark else None,
        "verdicts": len(verdicts),
        "omslag": (latest_omslag(deploys) or {}).get("ts"),
    }


# ====================================================================
# Periode-aggregatie voor de perioderapportage. Twee vragen, strikt
# gescheiden: vraag A (directe-identifier-lekken, uit het grootboek via
# is_directe_lek) en vraag B (quasi-oppervlak + herleidbaarheidsmeting uit
# reid.jsonl). Leest trend.jsonl (durabel) plus verdicts.jsonl en reid.jsonl.
# ====================================================================

import math as _math
from datetime import date as _date


def _wilson(clean: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """95%-Wilson-score-interval voor een proportie; None bij lege noemer.

    Wilson en niet de normale benadering: bij recall dicht bij 1 en kleine n
    (weinig dossiers) is de normale benadering te optimistisch en kan de
    ondergrens boven 1 of onder 0 vallen.
    """
    if total <= 0:
        return None
    p = clean / total
    denom = 1.0 + z * z / total
    centre = p + z * z / (2 * total)
    margin = z * _math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return ((centre - margin) / denom, (centre + margin) / denom)


def _row_moment(row: dict[str, Any]) -> _date | None:
    """Wanneer de redactor de records verwerkte (record_last), val terug op
    het analysemoment. Dat is de juiste x-as: hij zegt welke redactorversie
    gemeten is (zie het commentaar bij trend_row)."""
    for key in ("record_last", "timestamp"):
        raw = row.get(key)
        if not raw:
            continue
        try:
            return datetime.fromisoformat(str(raw)).date()
        except ValueError:
            try:
                return _date.fromisoformat(str(raw)[:10])
            except ValueError:
                continue
    return None


def periode_trend(
    trend_rows: list[dict[str, Any]], sinds: _date, tot: _date
) -> list[dict[str, Any]]:
    """Trendrijen waarvan het verwerkingsmoment binnen [sinds, tot] valt."""
    keep = []
    for row in trend_rows:
        moment = _row_moment(row)
        if moment is not None and sinds <= moment <= tot:
            keep.append(row)
    return keep


def periode_canary_recall(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Gepoolde strikte recall over de canary-rijen die tellingen dragen.

    ``None`` als geen enkele rij injectietellingen heeft (oude rijen van vóór
    de trend-uitbreiding, of een periode zonder canary-run) — dan is de recall
    voor deze periode niet te onderbouwen, en dat hoort het rapport te zeggen
    in plaats van een getal te verzinnen.
    """
    total = clean = partial = missed = 0
    n = 0
    for row in rows:
        inj = row.get("injections") or {}
        if not inj.get("total"):
            continue
        total += inj.get("total", 0)
        clean += inj.get("clean", 0)
        partial += inj.get("partial", 0)
        missed += inj.get("missed", 0)
        n += 1
    if n == 0 or total == 0:
        return None
    ci = _wilson(clean, total)
    return {
        "batches": n,
        "total": total,
        "clean": clean,
        "partial": partial,
        "missed": missed,
        "strict_recall": clean / total,
        "ci95": ci,
    }


def periode_directe_lekken(
    verdicts: list[dict[str, Any]], batch_ids: set[str]
) -> dict[str, Any]:
    """Vraag A: bevestigde directe/zwakke identifier-lekken in de periode.

    Een lek hoort bij de periode waarin de dáta verwerkt is, niet waarin
    beoordeeld werd — dus filteren op batch, niet op reviewdatum. Telt per
    herleidbaarheidslaag; een lek zonder expliciet oordeel valt via
    ``is_directe_lek`` terug op het type en landt onder ``onbepaald``.
    """
    from shadowlab.review import is_derde_naam, is_directe_lek, latest_verdicts

    per_laag = {"direct": 0, "zwak": 0, "onbepaald": 0}
    per_type: dict[str, int] = {}
    derden = 0
    # Laatste oordeel per plek: een herzien lek mag niet twee keer tellen.
    for row in latest_verdicts(verdicts).values():
        if str(row.get("batch_id") or "") not in batch_ids:
            continue
        if is_derde_naam(row):
            derden += 1
            continue
        if not is_directe_lek(row):
            continue
        laag = row.get("herleidbaarheid")
        per_laag[laag if laag in ("direct", "zwak") else "onbepaald"] += 1
        t = row.get("type") or "?"
        per_type[t] = per_type.get(t, 0) + 1
    per_laag["totaal"] = per_laag["direct"] + per_laag["zwak"] + per_laag["onbepaald"]
    return {"per_laag": per_laag, "per_type": per_type, "derden": derden}


def periode_quasi_oppervlak(
    verdicts: list[dict[str, Any]], batch_ids: set[str]
) -> int:
    """Vraag B, telkant: verdicts met herleidbaarheid ``quasi`` in de periode.

    Dit is het bewust behouden mozaiek-oppervlak (datum, locatie, ...), de
    ingang voor de identificeerbaarheidsmeting — geen lek, wel risicomateriaal.
    Laatste oordeel per plek: na een ``--herzie``-ronde staat dezelfde plek
    meer dan eens in het grootboek.
    """
    from shadowlab.review import latest_verdicts

    return sum(
        1
        for row in latest_verdicts(verdicts).values()
        if str(row.get("batch_id") or "") in batch_ids
        and row.get("herleidbaarheid") == "quasi"
    )


def _gemeten_op(row: dict[str, Any]) -> _date | None:
    """ISO-datum van een reid-record; een onleesbare datum telt de run niet mee."""
    raw = row.get("gemeten_op")
    if not raw:
        return None
    try:
        return _date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def periode_reid_meting(
    reid_rows: list[dict[str, Any]] | None,
    *,
    sinds: _date,
    tot: _date,
) -> dict[str, Any] | None:
    """Kies de reid-run die vraag B voedt.

    Alleen ``gemeten_op`` in [sinds, tot]. Een volledige run gaat vóór een
    latere onvolledige: een afgebroken nacht mag een geslaagde meting niet
    wegdrukken. Alleen-onvolledig is wél een uitkomst, maar dan als ondergrens
    — anders presenteert het rapport een gat als een nulaantal. Geen run is
    ``None``: dan zegt het rapport 'niet gemeten' en vult niets in uit het
    quasi-oppervlak.
    """
    if not reid_rows:
        return None
    in_periode: list[tuple[int, _date, dict[str, Any]]] = []
    for i, row in enumerate(reid_rows):
        dag = _gemeten_op(row)
        if dag is not None and sinds <= dag <= tot:
            in_periode.append((i, dag, row))
    if not in_periode:
        return None
    volledig = [item for item in in_periode if item[2].get("volledig") is True]
    kandidaten = volledig or in_periode
    _i, _dag, run = max(kandidaten, key=lambda item: (item[1], item[0]))
    n_onvolledig = sum(1 for _i, _d, r in in_periode if r.get("volledig") is not True)
    wc = run.get("worst_case") or {}
    return {
        "run": run,
        "runs": len(in_periode),
        "onvolledig": n_onvolledig,
        "ondergrens": run.get("volledig") is not True or bool(wc.get("ondergrens")),
    }


def periode_rapport(
    trend_rows: list[dict[str, Any]],
    verdicts: list[dict[str, Any]],
    *,
    sinds: _date,
    tot: _date,
    reid_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assembleer de periode-aggregatie; zie periode_rapport_markdown voor de vorm."""
    rows = periode_trend(trend_rows, sinds, tot)
    batch_ids = {str(r.get("batch_id") or "") for r in rows if r.get("batch_id")}
    productie = sum((r.get("production_records") or 0) for r in rows)
    canary_batches = [r for r in rows if (r.get("injections") or {}).get("total")]
    return {
        "sinds": sinds.isoformat(),
        "tot": tot.isoformat(),
        "volume": {
            "batches": len(rows),
            "productie_records": productie,
            "canary_batches": len(canary_batches),
        },
        "vraag_a": {
            "recall": periode_canary_recall(rows),
            "lekken": periode_directe_lekken(verdicts, batch_ids),
        },
        "vraag_b": {
            "quasi_oppervlak": periode_quasi_oppervlak(verdicts, batch_ids),
            "meting": periode_reid_meting(reid_rows, sinds=sinds, tot=tot),
        },
    }


def _fmt_pct(value: float | None) -> str:
    return "n.v.t." if value is None else f"{value * 100:.1f}%"


def _meetlat_gerapporteerd_model(herkomst: dict[str, Any]) -> str | None:
    """Het model dat de meetlat meldde; anders wat er gevraagd is.

    Codex meldt ``model_gerapporteerd`` niet (None), grok wel als lijst.
    Zonder deze terugval zou de rapportregel voor codex leeg blijven.
    """
    gerapporteerd = herkomst.get("model_gerapporteerd")
    if isinstance(gerapporteerd, (list, tuple)):
        if gerapporteerd:
            return ", ".join(str(x) for x in gerapporteerd)
    elif gerapporteerd:
        return str(gerapporteerd)
    gevraagd = herkomst.get("model_gevraagd")
    return str(gevraagd) if gevraagd else None


def _fmt_k_verdeling(verdeling: dict[str, Any]) -> str:
    delen: list[str] = []
    for label, waarde in verdeling.items():
        pct = waarde if isinstance(waarde, (int, float)) else None
        delen.append(f"{label} {_fmt_pct(pct)}")
    return ", ".join(delen)


def _fmt_regime(regime: dict[str, Any] | None) -> str:
    """Het regime zoals de redactor het meldde; nooit een aangenomen waarde."""
    if not isinstance(regime, dict):
        return "onbekend (de redactor van deze run meldde het niet)"
    rdt = regime.get("redact_date_time")
    rdt_zin = {False: "uit", True: "aan"}.get(rdt, "?") if isinstance(rdt, bool) else "?"
    datumop = regime.get("datumoperator") or "?"
    delen = [f"datumoperator {datumop}", f"REDACT_DATE_TIME {rdt_zin}"]
    if datumop == "geen" and rdt is False:
        delen.append("volledige datums blijven staan")
    gliner = regime.get("gliner")
    if isinstance(gliner, bool):
        delen.append(f"GLiNER {'aan' if gliner else 'uit'}")
    drempel = regime.get("score_threshold")
    if isinstance(drempel, (int, float)) and not isinstance(drempel, bool):
        delen.append(f"scoredrempel {drempel:g}")
    rescans = {
        "caps_rescan": "hoofdletter-herscan",
        "initials_rescan": "initialen-herscan",
        "name_extend": "naam-uitbreiding",
        "urldecode_rescan": "URL-herscan",
    }
    bekend = {k: regime[k] for k in rescans if isinstance(regime.get(k), bool)}
    if bekend:
        uit = [rescans[k] for k, v in bekend.items() if not v]
        if uit:
            delen.append("uit: " + ", ".join(uit))
        elif len(bekend) == len(rescans):
            delen.append("alle rescans aan")
    return ", ".join(delen)


def _vraag_b_meting_regels(meting: dict[str, Any]) -> list[str]:
    """Markdown-regels voor de reid-run die vraag B voedt."""
    run = meting["run"]
    regels: list[str] = []
    verdeling = run.get("k_verdeling") or {}
    if verdeling:
        regels.append(f"k-verdeling: {_fmt_k_verdeling(verdeling)}.")
    wc = run.get("worst_case") or {}
    recall = wc.get("worst_case_recall")
    recall_zin = _fmt_pct(recall if isinstance(recall, (int, float)) else None)
    onder = " (ondergrens)" if meting.get("ondergrens") else ""
    regels.append(f"Worst-case-recall {recall_zin}{onder}.")
    meetlat_zinnen: list[str] = []
    for ml in run.get("meetlatten") or []:
        herkomst = ml.get("herkomst") or {}
        naam = herkomst.get("meetlat") or "?"
        model = _meetlat_gerapporteerd_model(herkomst)
        if model:
            meetlat_zinnen.append(f"Meetlat {naam}: {model}.")
    if meetlat_zinnen:
        regels.append(" ".join(meetlat_zinnen))
    kennis = run.get("achtergrondkennis") or "?"
    drempel = run.get("drempel")
    drempel_zin = "?" if drempel is None else str(drempel)
    regels.append(
        f"Regime: {_fmt_regime(run.get('regime'))}. "
        f"Achtergrondkennis: {kennis}. Drempel: {drempel_zin}."
    )
    regels.append("Deze uitkomst is gemeten op een synthetische populatie.")
    n_onvol = int(meting.get("onvolledig") or 0)
    n_runs = int(meting.get("runs") or 0)
    if n_onvol:
        regels.append(
            f"Onvolledige runs in deze periode: {n_onvol} (van {n_runs})."
        )
    return regels


def periode_rapport_markdown(rapport: dict[str, Any]) -> str:
    """Render de periode-aggregatie als Markdown-rapport.

    Structuur: eerst de kernuitkomst (de twee vragen in één oogopslag), dan de
    onderbouwing per vraag, dan methodiek en beperkingen. Een externe lezer
    ziet de bodemregel eerst; de nuance staat eronder, niet ervoor.
    """
    v = rapport["volume"]
    a = rapport["vraag_a"]
    recall = a["recall"]
    lek = a["lekken"]["per_laag"]
    vraag_b = rapport["vraag_b"]
    quasi = vraag_b["quasi_oppervlak"]
    meting = vraag_b.get("meting")

    if recall is None:
        recall_zin = "geen canary-run in deze periode — recall niet te onderbouwen"
    else:
        ci = recall["ci95"]
        ci_zin = "" if ci is None else f" (95%-CI {_fmt_pct(ci[0])}–{_fmt_pct(ci[1])})"
        recall_zin = (
            f"strikte recall {_fmt_pct(recall['strict_recall'])}{ci_zin} over "
            f"{recall['total']} canary-injecties"
        )

    if meting is None:
        vraag_b_kern = (
            f"{quasi} bewust behouden quasi-identificatoren; het "
            "herleidbaarheidsrisico in deze periode is niet gemeten."
        )
    else:
        wc = meting["run"].get("worst_case") or {}
        recall_b = wc.get("worst_case_recall")
        recall_b_zin = _fmt_pct(
            recall_b if isinstance(recall_b, (int, float)) else None
        )
        onder = " (ondergrens)" if meting.get("ondergrens") else ""
        vraag_b_kern = (
            f"{quasi} bewust behouden quasi-identificatoren; worst-case-recall "
            f"{recall_b_zin}{onder} op de synthetische populatie."
        )

    L: list[str] = []
    L.append(f"# PII-redactor kwaliteitsrapportage — {rapport['sinds']} t/m {rapport['tot']}")
    L.append("")
    L.append("## Kernuitkomst")
    L.append("")
    L.append(
        f"- **Directe-identifier-lekken (vraag A):** {lek['totaal']} bevestigd "
        f"({lek['direct']} direct, {lek['zwak']} zwak, {lek['onbepaald']} onbepaald)."
    )
    L.append(f"- **Redactiekwaliteit:** {recall_zin}.")
    L.append(f"- **Herleidbaarheidsoppervlak (vraag B):** {vraag_b_kern}")
    L.append("")
    L.append("## Vraag A — directe-identifier-lekken")
    L.append("")
    L.append("Wat de redactor liet staan en na review een echte identifier bleek, "
             "per herleidbaarheidslaag (blootstellingsnorm A/B–C).")
    L.append("")
    L.append("| Laag | Aantal |")
    L.append("|---|---|")
    L.append(f"| direct (BSN, IBAN, polis, e-mail, telefoon, volledig adres) | {lek['direct']} |")
    L.append(f"| zwak (losse voornaam) | {lek['zwak']} |")
    L.append(f"| onbepaald (nog niet handmatig geclassificeerd) | {lek['onbepaald']} |")
    L.append(f"| **totaal** | **{lek['totaal']}** |")
    if a["lekken"]["per_type"]:
        L.append("")
        L.append("Per type: " + ", ".join(
            f"{t} {n}" for t, n in sorted(a["lekken"]["per_type"].items())
        ) + ".")
    derden = a["lekken"].get("derden", 0)
    if derden:
        L.append("")
        L.append(
            f"Niet meegeteld: {derden} bevestigde naam/namen van derden (behandelaar, "
            "instelling). Die maken de tekst niet herleidbaar tot de cliënt "
            "(besluit 15-10), maar zijn met een aandoening en een regio wel "
            "mozaïek-oppervlak voor vraag B."
        )
    L.append("")
    L.append("## Vraag B — herleidbaarheid van wat overblijft")
    L.append("")
    L.append(
        f"In deze periode zijn {quasi} residuals geclassificeerd als "
        "quasi-identificator (datum, locatie, beroep, aandoening): bewust niet "
        "geredigeerd, maar samen het herleidbaarheidsoppervlak. Of dat tot een "
        "cliënt herleidbaar is, is een identificeerbaarheidsvraag (AVG, overw. "
        "26), geen lek-telling."
    )
    L.append("")
    if meting is None:
        L.append("Het herleidbaarheidsrisico in deze periode is niet gemeten.")
    else:
        L.extend(_vraag_b_meting_regels(meting))
    L.append("")
    L.append("## Volume en methodiek")
    L.append("")
    L.append(
        f"- Periode: {rapport['sinds']} t/m {rapport['tot']}, {v['batches']} "
        f"batch(es), {v['productie_records']} productie-records, "
        f"{v['canary_batches']} canary-batch(es)."
    )
    L.append(
        "- Vraag A is de canary-recall + het reviewgrootboek; de eenheid is "
        "geïnjecteerde canaries, niet dossiers. Bij enkele honderden dossiers "
        "per jaar blijft een echte-misser-schatting kwalitatief, geen strak "
        "interval."
    )
    if meting is None:
        L.append(
            "- Vraag B telt het quasi-oppervlak; het herleidbaarheidsrisico in "
            "deze periode is niet gemeten en wordt niet afgeleid uit die telling."
        )
    else:
        L.append(
            "- Vraag B telt het quasi-oppervlak en neemt de herleidbaarheidsmeting "
            "uit reid.jsonl: k-verdeling en worst-case-recall op een synthetische "
            "populatie."
        )
    L.append(
        "- De cijfers komen uit trend.jsonl (durabel), verdicts.jsonl en "
        "reid.jsonl; er zit geen dossierinhoud in dit rapport."
    )
    L.append("")
    return "\n".join(L)


def generate_periode_report(
    *,
    report_dir: Path,
    review_dir: Path,
    sinds: _date,
    tot: _date,
    out_path: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Bouw het periode-rapport uit trend.jsonl, verdicts.jsonl en reid.jsonl.

    Leest bewust trend.jsonl (durabel, overleeft de bewaartermijn) en niet de
    summaries; ontbreekt reid.jsonl, dan is er geen run. Schrijft naar
    ``out_path`` als dat gegeven is. Geeft (rapport, md).
    """
    from shadowlab.review import load_verdicts, verdicts_path

    trend_rows = _load_jsonl(report_dir / TREND_FILENAME)
    verdicts = load_verdicts(verdicts_path(review_dir))
    reid_rows = _load_jsonl(report_dir / REID_FILENAME)
    rapport = periode_rapport(
        trend_rows, verdicts, sinds=sinds, tot=tot, reid_rows=reid_rows
    )
    md = periode_rapport_markdown(rapport)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
    return rapport, md
