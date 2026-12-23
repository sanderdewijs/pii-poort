"""
Orchestration for shadowlab analysis: resolve layers, mask tokens, match
canaries, write findings + summary per batch.

Canary classification (per injection):

* **missed** — full surface form is still a substring of the redacted text
  (legacy "redactor-miss" semantics; drives surface_recall).
* **partial** — full surface gone, but ≥1 significant fragment still leaks
  as a whole word (drives the gap between surface_recall and strict_recall).
* **clean** — no full surface and no leaked fragments (strict_recall numerator).

Fragment heuristic (documented in docs/shadowlab-ontwerp.md):

* Split the surface into alphanumeric runs of length ≥ ``FRAGMENT_MIN_LEN`` (4).
* Drop Dutch stopwords / tussenvoegsels in ``FRAGMENT_STOPWORDS``.
* A fragment is *leaked* only when it appears as a whole word (alphanumeric
  word-boundary, case-insensitive) in the redacted text — so "van" alone
  never counts, and a fragment embedded in a longer token does not either.
* This is an upper bound on real leakage (common words can false-positive).

Over-redactie (wat de redactor wegnam dat geen PII was) hoort níet bij
deze residual-telling. ``spans`` wordt uitgelijnd op ``TOKEN_PATTERN`` in
de geredigeerde tekst; zie ``align_redaction_spans``. Afwijkende aantallen
worden als ``unaligned`` geteld, nooit stilzwijgend verkeerd gekoppeld.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.pseudonymizer import TOKEN_PATTERN, mask_tokens
from shadowlab.analyze.layer_gliner import create_gliner_layer
from shadowlab.analyze.layer_ollama import create_ollama_layer
from shadowlab.analyze.layer_presidio import LayerFn, create_presidio_layer, snippet

# name → factory. Default analyze stays presidio-only (dependency-light);
# enable B/C explicitly with ``--layers presidio,gliner,ollama``.
LAYER_FACTORIES: dict[str, Callable[[], LayerFn]] = {
    "presidio": create_presidio_layer,
    "gliner": create_gliner_layer,
    "ollama": create_ollama_layer,
}

AVAILABLE_LAYERS: list[str] = sorted(LAYER_FACTORIES)

# Bronwaarden waarmee de canary-runner zijn eigen verkeer merkt. Sinds
# 01-08-2026 (zie ``ShadowlabConfig.source``) is dat ``shadowlab-canary``;
# canaries van daarvoor droegen nog de bron van de bronapplicatie en zijn
# alleen aan hun manifest te herkennen — vandaar dat ``analyze_batch`` een
# record óók als canary telt zodra het ground truth in het manifest heeft.
CANARY_SOURCES: frozenset[str] = frozenset({"shadowlab-canary"})

# Stroomwaarden in de samenvatting, het trendbestand en de rapportkop.
STREAM_CANARY = "canary"
STREAM_PRODUCTION = "productie"
STREAM_MIXED = "gemengd"
STREAM_UNKNOWN = "onbekend"

# Significant surface fragments for partial-leak detection.
FRAGMENT_MIN_LEN = 4
# Dutch stopwords / tussenvoegsels / short address noise. Most are <4 chars
# and already filtered by length; listed explicitly for documentation and
# future min-length changes. Matched case-insensitively.
FRAGMENT_STOPWORDS: frozenset[str] = frozenset(
    {
        "van",
        "der",
        "den",
        "de",
        "het",
        "een",
        "ter",
        "ten",
        "aan",
        "bij",
        "str",  # common street-name abbreviation fragment
    }
)

# Alphanumeric runs (ASCII + common Latin-1 letters for NL names/places).
_ALNUM_RUN_RE = re.compile(
    rf"[0-9A-Za-zÀ-ÖØ-öø-ÿ]{{{FRAGMENT_MIN_LEN},}}"
)

# Score-emmers voor redactiebeslissingen. Lage scores zijn de verdachte:
# een ziektenaam of briefaanhef op 0.55, niet een BSN op 1.0. De grenzen
# zijn links-gesloten zodat 0.6 in de emmer "net boven de drempel" valt.
REDACTION_SCORE_BUCKETS: tuple[str, ...] = (
    "0.0-0.6",
    "0.6-0.7",
    "0.7-0.8",
    "0.8-0.9",
    "0.9-1.0",
)


def resolve_layers(names: Iterable[str] | None = None) -> list[tuple[str, LayerFn]]:
    """Instantiate requested layers; raise with available list if unknown."""
    requested = list(names) if names is not None else ["presidio"]
    if not requested:
        requested = ["presidio"]
    resolved: list[tuple[str, LayerFn]] = []
    for name in requested:
        factory = LAYER_FACTORIES.get(name)
        if factory is None:
            available = ", ".join(AVAILABLE_LAYERS) if AVAILABLE_LAYERS else "(geen)"
            raise ValueError(
                f"Laag '{name}' is niet beschikbaar. "
                f"Beschikbare lagen: {available}."
            )
        resolved.append((name, factory()))
    return resolved


def load_manifest_index(
    manifest_paths: Iterable[Path],
) -> dict[str, list[dict[str, Any]]]:
    """Build ``request_id → [injection…]`` from one or more manifest files.

    Dry-run entries (``request_id`` is null) are skipped — they never join
    a batch. Each injection is annotated with the entry's difficulty.
    """
    index: dict[str, list[dict[str, Any]]] = {}
    for path in manifest_paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            request_id = entry.get("request_id")
            if not request_id:
                continue
            difficulty = entry.get("difficulty", "unknown")
            # Ontbreekt bij manifesten van vóór 18-08-2026; die zijn generatie 1.
            template_set = int(entry.get("template_set", 1) or 1)
            for injection in entry.get("injections", []):
                index.setdefault(str(request_id), []).append(
                    {
                        "type": injection["type"],
                        "surface": injection["surface"],
                        "canonical": injection.get("canonical"),
                        "difficulty": difficulty,
                        "template_set": template_set,
                        # v5: niet elke injectie hoort weg te gaan. Ontbreekt
                        # het veld, dan komt het manifest van vóór v5 en geldt
                        # het oude gedrag — dat is hier de default, niet een
                        # gok (datum-operator-ontwerp.md §5).
                        "expect": injection.get("expect") or EXPECT_GONE,
                        "expect_rest": injection.get("expect_rest"),
                        "template_id": entry.get("template_id"),
                    }
                )
    return index


def discover_manifest_paths(manifest: Path | None, default_dir: Path) -> list[Path]:
    """Resolve ``--manifest`` (file or dir) or the default manifest directory."""
    target = manifest if manifest is not None else default_dir
    if not target.exists():
        return []
    if target.is_file():
        return [target]
    return sorted(target.glob("canary-manifest-*.jsonl"))


def discover_batch_paths(
    batches: list[Path] | None, inbox_dir: Path
) -> list[Path]:
    """Resolve ``--batch`` files or every ``shadow-batch-*.jsonl`` in the inbox.

    The search recurses: a filtered export writes each stream to its own
    subdirectory (``vault-shadowlab/``, ``source-<naam>/``) and rsync
    mirrors that layout into the inbox. A non-recursive glob would silently
    skip every fetched batch — analysed nothing, deleted nothing.
    """
    if batches:
        missing = [p for p in batches if not p.is_file()]
        if missing:
            names = ", ".join(str(p) for p in missing)
            raise FileNotFoundError(f"Batchbestand(en) niet gevonden: {names}")
        return list(batches)
    if not inbox_dir.is_dir():
        return []
    return sorted(inbox_dir.rglob("shadow-batch-*.jsonl"))


def find_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """Non-overlapping substring matches of ``needle`` in ``text``."""
    if not needle:
        return []
    out: list[tuple[int, int]] = []
    start = 0
    while True:
        idx = text.find(needle, start)
        if idx < 0:
            break
        end = idx + len(needle)
        out.append((idx, end))
        start = end
    return out


def spans_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return not (a_end <= b_start or a_start >= b_end)


EXPECT_GONE = "weg"
EXPECT_SURVIVES = "blijft"
EXPECT_REDUCED = "gereduceerd"
"""Spiegelt ``EXPECTATIONS`` in ``shadowlab/canary/templates.py``.

Hier als losse constanten en niet als import, om dezelfde reden als
``REDACTED_TYPES``: de analyse leest manifesten die door een óudere
sjabloonset geschreven kunnen zijn, en moet dus tegen de waarde in het bestand
werken, niet tegen de waarde die de huidige code genereert. Een manifest van
vóór v5 draagt het veld niet en telt als ``weg`` — het oude gedrag.
"""


def classify_expectation(injection: dict[str, Any], redacted: str) -> str:
    """``ok`` of de reden waarom niet, voor een injectie die niet weg hoort.

    ``blijft``: de waarde moet er teken voor teken nog staan. Staat hij er
    niet, dan heeft de redactor iets weggehaald wat de keten nodig heeft
    (``kapot``).

    ``gereduceerd``: de volledige waarde moet weg zijn én het jaartal moet
    blijven staan. Drie uitkomsten, en het onderscheid doet ertoe:
    ``niet_gereduceerd`` betekent dat de datum er nog helemaal staat — de
    toestand vóór de uitrol van de datumoperator, dus het nulpunt en geen
    regressie. ``te_veel_weg`` betekent dat de datum weg is maar het jaar
    ook, en dát is de fout die de bruikbaarheid sloopt.
    """
    surface = str(injection.get("surface") or "")
    expect = str(injection.get("expect") or EXPECT_GONE)
    if expect == EXPECT_SURVIVES:
        return "ok" if surface and surface in redacted else "kapot"
    if expect == EXPECT_REDUCED:
        rest = injection.get("expect_rest")
        if surface and surface in redacted:
            return "niet_gereduceerd"
        if rest and str(rest) in redacted:
            return "ok"
        return "te_veel_weg"
    return "ok"


def significant_fragments(surface: str) -> list[str]:
    """Alphanumeric runs ≥ ``FRAGMENT_MIN_LEN``, minus stopwords (casefold)."""
    if not surface:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for match in _ALNUM_RUN_RE.finditer(surface):
        frag = match.group(0)
        key = frag.casefold()
        if key in FRAGMENT_STOPWORDS or key in seen:
            continue
        seen.add(key)
        out.append(frag)
    return out


def find_leaked_fragments(
    surface: str, redacted: str
) -> list[dict[str, Any]]:
    """Whole-word fragment leaks of ``surface`` inside ``redacted``.

    Each hit is ``{"fragment": str, "start": int, "end": int}`` using the
    span in the redacted text. Matching is case-insensitive; boundaries are
    alphanumeric (not only ``\\b``), so a fragment inside a longer word is
    not counted.
    """
    if not surface or not redacted:
        return []
    leaked: list[dict[str, Any]] = []
    for frag in significant_fragments(surface):
        # Alphanumeric word boundaries (handles hyphens, punctuation, tokens).
        pattern = re.compile(
            r"(?<![0-9A-Za-zÀ-ÖØ-öø-ÿ])"
            + re.escape(frag)
            + r"(?![0-9A-Za-zÀ-ÖØ-öø-ÿ])",
            re.IGNORECASE,
        )
        for match in pattern.finditer(redacted):
            leaked.append(
                {
                    "fragment": match.group(0),
                    "start": match.start(),
                    "end": match.end(),
                }
            )
    return leaked


def _empty_class_counts() -> dict[str, int]:
    return {"clean": 0, "partial": 0, "missed": 0}


def _bump_class(
    by_key: dict[str, dict[str, int]], key: str, classification: str
) -> None:
    bucket = by_key.setdefault(key, _empty_class_counts())
    bucket[classification] += 1


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def classify_stream(
    canary_records: int, production_records: int, *, sources_seen: bool
) -> str:
    """Welke stroom deze batch draagt: canary, productie, gemengd of onbekend.

    Waarom dit in de samenvatting hoort: de nachtrun levert elke nacht twee
    batches die dertig seconden na elkaar geschreven worden en verder
    identiek ogen. Wie het rapport openslaat moest tot nu toe raden aan de
    hand van een *afwezige* waarde ("recall is n.v.t., dus dit zal de
    steekproef zijn"). Dat raadwerk faalt precies wanneer het ertoe doet:
    mislukt de canary-injectie een nacht, dan leest die batch als productie
    en lijken 83 residuals uit verzonnen tekst opeens echte kandidaat-lekken.

    Nul canary-records is geen bewijs van productie — een lege bron is dat
    nooit. Daarom ``onbekend`` zodra geen enkel record een bronveld draagt;
    dat zijn de batches van vóór deze kolom.
    """
    if canary_records and production_records:
        return STREAM_MIXED
    if canary_records:
        return STREAM_CANARY
    if production_records and sources_seen:
        return STREAM_PRODUCTION
    return STREAM_UNKNOWN


def align_redaction_spans(
    redacted_text: str, spans: list[Any]
) -> list[tuple[Any, int, int]] | None:
    """Koppel redactor-spans aan tokenposities in de geredigeerde tekst.

    Waarom dit bestaat: de offsets in ``spans`` verwijzen naar de *originele*
    tekst, en die verlaat de VPS bewust nooit. Tot deze functie keek
    shadowlab alleen naar wat er *bleef staan* — over-redactie (een
    ziektenaam, een dosering, een briefaanhef) was onzichtbaar, terwijl de
    beslissingslijst al in elke batch zit.

    De uitlijning is reconstrueerbaar omdat ``pseudonymize_text``
    niet-overlappende, op originele positie gesorteerde spans vervangt in
    die volgorde: het k-de ``TOKEN_PATTERN``-voorkomen hoort bij
    ``spans[k]``. Wijkt het aantal tokens af van ``len(spans)``, dan is
    die garantie gebroken (bijvoorbeeld omdat de brontekst zelf iets
    token-vormigs bevatte). Dan geven we ``None`` terug: niets toewijzen
    is beter dan stilzwijgend de verkeerde span aan het verkeerde token
    koppelen — dat is precies het soort fout dat dit project zoekt.
    """
    tokens = list(TOKEN_PATTERN.finditer(redacted_text))
    if len(tokens) != len(spans):
        return None
    return [
        (span, match.start(), match.end())
        for span, match in zip(spans, tokens, strict=True)
    ]


MASK_RUN_RE = re.compile(r"#{3,}")
MASK_DOMINANCE = 0.5
"""Vanaf welk aandeel ``#`` een vondst over het masker zelf gaat, niet over PII."""


def is_mask_finding(masked_text: str, start: int, end: int) -> bool:
    """Slaat deze vondst op de maskering van de redactor in plaats van op PII?

    ``mask_tokens`` vervangt ``<TYPE_hex>`` door een even lange rij ``#`` zodat
    de lagen niet over de tokens zelf struikelen. Dat lost tokenvormige valse
    positieven op, maar niet de andere: een model dat ``BSN ###############``
    leest, meldt keurig "hier staat een BSN" — terwijl dat masker juist het
    bewijs is dát de BSN weg is.

    In de canary-stroom was 69% van alle residuals van dit soort (173 van 251),
    en in productie kwamen ze ook voor. Ze telden allemaal mee in ``residual_count``
    en in de vals-positief-kant van het gate-ijkpunt.

    De grens op 50% en niet op "bevat een maskerreeks": een naam die pal naast
    een token staat, hoort een residual te blijven. Getoetst aan menselijke
    oordelen: geen van de vondsten die de regel onderdrukt was als lek
    beoordeeld.
    """
    hit = masked_text[start:end]
    if not hit or not MASK_RUN_RE.search(hit):
        return False
    return hit.count("#") / len(hit) >= MASK_DOMINANCE


def redaction_score_bucket(score: Any) -> str:
    """Emmer voor een redactorscore; ontbrekende of onleesbare scores vallen laag.

    Laag is de veilige kant: een ontbrekende score hoort bij de verdachte
    emmer, niet bij de zekere 0.9–1.0 van een manifest-treffer.
    """
    try:
        value = float(score)
    except (TypeError, ValueError):
        value = 0.0
    if value < 0.6:
        return "0.0-0.6"
    if value < 0.7:
        return "0.6-0.7"
    if value < 0.8:
        return "0.7-0.8"
    if value < 0.9:
        return "0.8-0.9"
    return "0.9-1.0"


def analyze_batch(
    batch_path: Path,
    findings_dir: Path,
    manifest_index: dict[str, list[dict[str, Any]]],
    layers: list[tuple[str, LayerFn]],
) -> dict[str, Any]:
    """Run all layers on one batch; write findings + summary; return summary."""
    records = _load_jsonl(batch_path)
    batch_stem = batch_path.stem

    findings_out: list[dict[str, Any]] = []
    injections_by_type: Counter[str] = Counter()
    injections_by_difficulty: Counter[str] = Counter()
    misses_by_type: Counter[str] = Counter()
    misses_by_difficulty: Counter[str] = Counter()
    partials_by_type: Counter[str] = Counter()
    partials_by_difficulty: Counter[str] = Counter()
    class_by_type: dict[str, dict[str, int]] = {}
    class_by_difficulty: dict[str, dict[str, int]] = {}
    catches_by_layer: Counter[str] = Counter()
    catches_by_type: Counter[str] = Counter()
    catches_by_difficulty: Counter[str] = Counter()
    catches_missed_total = 0
    catches_partial_total = 0
    injections_seen = 0
    usability_seen = 0
    usability_by_expect: Counter[str] = Counter()
    template_sets: Counter[int] = Counter()
    clean_total = 0
    partial_total = 0
    redactor_misses_total = 0
    layer_catches_total = 0
    residual_count = 0
    record_timestamps: list[str] = []
    source_counts: Counter[str] = Counter()
    canary_records = 0
    production_records = 0
    masked_count = 0
    redaction_total = 0
    unaligned_records = 0
    redactions_by_recognizer: Counter[str] = Counter()
    redactions_by_type: Counter[str] = Counter()
    redactions_by_layer: Counter[str] = Counter()
    redactions_by_score: Counter[str] = Counter()

    # Per-batch counters for layers that expose ``stats`` / ``reset_stats``
    # (e.g. Ollama parse_failures + discarded hallucinations).
    for _name, layer_fn in layers:
        reset = getattr(layer_fn, "reset_stats", None)
        if callable(reset):
            reset()

    for record in records:
        redacted = record.get("redacted_text") or ""
        request_id = str(record.get("request_id", ""))
        # Wanneer de *redactor* dit record verwerkte — niet wanneer wij het
        # analyseren. Die twee liggen bij de steekproefstroom dagen uit
        # elkaar, en dat verschil bepaalt of een residual iets zegt over de
        # code die nu draait (zie ``record_window`` in de samenvatting).
        record_timestamp = record.get("timestamp")
        if record_timestamp:
            record_timestamps.append(str(record_timestamp))
        # De exporteur schrijft ``source`` op elk record; alleen batches van
        # vóór die kolom missen hem. Dat veld draagt de stroomherkomst, en
        # zonder doorgeven eindigt het hier — precies waarom het rapport de
        # twee nachtelijke batches niet uit elkaar kon houden.
        source = str(record.get("source") or "")
        if source:
            source_counts[source] += 1
        masked = mask_tokens(redacted)

        layer_findings: list[dict[str, Any]] = []
        for _name, layer_fn in layers:
            layer_findings.extend(layer_fn(masked, record))

        injections = manifest_index.get(request_id, [])
        # Ground truth in het manifest is het harde bewijs dat dit een canary
        # is; de bronwaarde is het bewijs voor canary's waarvan de injectie
        # niets losliet, én voor de nachten waarin het manifest zoek is.
        is_canary = bool(source in CANARY_SOURCES or injections)
        if is_canary:
            canary_records += 1
        else:
            production_records += 1
        # (start, end, type, difficulty) for every canary leak span
        # (full-surface miss or partial fragment).
        canary_ranges: list[tuple[int, int, str, str]] = []

        for injection in injections:
            template_sets[int(injection.get("template_set", 1) or 1)] += 1
            inj_type = str(injection["type"])
            difficulty = str(injection["difficulty"])
            surface = str(injection["surface"])

            # Sjabloonset v5: niet elke injectie hoort weg te gaan. Een
            # tijdlijn moet er ongewijzigd uit komen en een volledige datum
            # hoort tot zijn jaar gereduceerd te worden
            # (datum-operator-ontwerp.md §5). Die twee beantwoorden een
            # andere vraag dan recall, dus ze blijven buiten élke recallteller
            # — inclusief injections_seen, de noemer. Zouden ze meetellen, dan
            # zakt strict_recall zodra een canary doet wat hij moet doen, en
            # dat is precies het soort stille vervuiling waar het
            # template_set-nummer voor bestaat.
            expect = str(injection.get("expect") or EXPECT_GONE)
            if expect != EXPECT_GONE:
                usability_seen += 1
                outcome = classify_expectation(injection, redacted)
                usability_by_expect[f"{expect}:{outcome}"] += 1
                if outcome != "ok":
                    findings_out.append(
                        {
                            "kind": "usability_miss",
                            "request_id": request_id,
                            "record_timestamp": record_timestamp,
                            "source": source,
                            "type": inj_type,
                            "difficulty": difficulty,
                            "template_id": injection.get("template_id"),
                            "expect": expect,
                            "outcome": outcome,
                            "surface": surface,
                            "canary": True,
                        }
                    )
                continue

            injections_seen += 1
            injections_by_type[inj_type] += 1
            injections_by_difficulty[difficulty] += 1

            occurrences = find_occurrences(redacted, surface)
            if occurrences:
                # Full surface still present → classic redactor miss.
                redactor_misses_total += 1
                misses_by_type[inj_type] += 1
                misses_by_difficulty[difficulty] += 1
                _bump_class(class_by_type, inj_type, "missed")
                _bump_class(class_by_difficulty, difficulty, "missed")
                for start, end in occurrences:
                    canary_ranges.append((start, end, inj_type, difficulty))

                miss_start, miss_end = occurrences[0]
                catching: list[str] = []
                for finding in layer_findings:
                    if any(
                        spans_overlap(
                            int(finding["start"]),
                            int(finding["end"]),
                            occ_start,
                            occ_end,
                        )
                        for occ_start, occ_end in occurrences
                    ):
                        catching.append(str(finding["layer"]))
                catching_layers = sorted(set(catching))
                caught = bool(catching_layers)
                if caught:
                    layer_catches_total += 1
                    catches_missed_total += 1
                    for layer_name in catching_layers:
                        catches_by_layer[layer_name] += 1
                    catches_by_type[inj_type] += 1
                    catches_by_difficulty[difficulty] += 1

                findings_out.append(
                    {
                        "kind": "redactor_miss",
                        "request_id": request_id,
                        "record_timestamp": record_timestamp,
                        "source": source,
                        "type": inj_type,
                        "surface": surface,
                        "start": miss_start,
                        "end": miss_end,
                        "difficulty": difficulty,
                        "caught": caught,
                        "caught_by": catching_layers,
                    }
                )
                continue

            # Surface fully gone — check significant fragments for partial leak.
            leaked = find_leaked_fragments(surface, redacted)
            if leaked:
                partial_total += 1
                partials_by_type[inj_type] += 1
                partials_by_difficulty[difficulty] += 1
                _bump_class(class_by_type, inj_type, "partial")
                _bump_class(class_by_difficulty, difficulty, "partial")
                for hit in leaked:
                    canary_ranges.append(
                        (
                            int(hit["start"]),
                            int(hit["end"]),
                            inj_type,
                            difficulty,
                        )
                    )

                catching = []
                for finding in layer_findings:
                    if any(
                        spans_overlap(
                            int(finding["start"]),
                            int(finding["end"]),
                            int(hit["start"]),
                            int(hit["end"]),
                        )
                        for hit in leaked
                    ):
                        catching.append(str(finding["layer"]))
                catching_layers = sorted(set(catching))
                caught = bool(catching_layers)
                if caught:
                    layer_catches_total += 1
                    catches_partial_total += 1
                    for layer_name in catching_layers:
                        catches_by_layer[layer_name] += 1
                    catches_by_type[inj_type] += 1
                    catches_by_difficulty[difficulty] += 1

                findings_out.append(
                    {
                        "kind": "redactor_partial",
                        "request_id": request_id,
                        "record_timestamp": record_timestamp,
                        "source": source,
                        "type": inj_type,
                        "surface": surface,
                        "difficulty": difficulty,
                        "leaked_fragments": leaked,
                        "caught": caught,
                        "caught_by": catching_layers,
                    }
                )
                continue

            # Fully clean.
            clean_total += 1
            _bump_class(class_by_type, inj_type, "clean")
            _bump_class(class_by_difficulty, difficulty, "clean")

        for finding in layer_findings:
            finding["record_timestamp"] = record_timestamp
            finding["source"] = source
            tagged = False
            for c_start, c_end, c_type, c_diff in canary_ranges:
                if spans_overlap(
                    int(finding["start"]), int(finding["end"]), c_start, c_end
                ):
                    finding["canary"] = True
                    finding["canary_type"] = c_type
                    finding["difficulty"] = c_diff
                    tagged = True
                    break
            if not tagged:
                finding["canary"] = False
                # Een vondst die vooral uit maskering bestaat, is geen
                # residual maar een artefact van de redactie zelf. Wél
                # bewaren en tellen: stilzwijgend weglaten zou verbergen dat
                # één laag dit stelselmatig doet (ollama deed het 163 keer).
                if is_mask_finding(masked, int(finding["start"]), int(finding["end"])):
                    finding["masked"] = True
                    masked_count += 1
                else:
                    residual_count += 1
            findings_out.append(finding)

        # Redactiebeslissingen gaan níet door de lus hierboven. Die lus telt
        # laag-vondsten als residual — wat er bleef staan. Dit is de andere
        # foutrichting: wat de redactor heeft weggehaald. Meeliften zou
        # over-redactie als lek rapporteren.
        raw_spans = record.get("spans")
        if isinstance(raw_spans, list):
            aligned = align_redaction_spans(redacted, raw_spans)
            if aligned is None:
                unaligned_records += 1
            else:
                for span, token_start, token_end in aligned:
                    if not isinstance(span, dict):
                        span = {}
                    rec_type = str(span.get("type") or "")
                    rec_layer = str(span.get("layer") or "")
                    rec_name = str(span.get("recognizer") or "")
                    rec_score = span.get("score")
                    redaction_total += 1
                    redactions_by_type[rec_type] += 1
                    redactions_by_layer[rec_layer] += 1
                    redactions_by_recognizer[rec_name] += 1
                    redactions_by_score[redaction_score_bucket(rec_score)] += 1
                    findings_out.append(
                        {
                            "kind": "redaction",
                            "request_id": request_id,
                            "record_timestamp": record_timestamp,
                            "source": source,
                            "type": rec_type,
                            "layer": rec_layer,
                            "score": rec_score,
                            "recognizer": rec_name,
                            "token_start": token_start,
                            "token_end": token_end,
                            "snippet": snippet(masked, token_start, token_end),
                            "canary": is_canary,
                        }
                    )

    # surface_recall = old substring definition (1 − full misses / injections)
    # strict_recall  = fully clean only (clean / injections)
    # redactor_recall kept as surface for trend continuity of that key.
    surface_recall = (
        1.0 - (redactor_misses_total / injections_seen)
        if injections_seen
        else None
    )
    strict_recall = (
        clean_total / injections_seen if injections_seen else None
    )
    redactor_recall = surface_recall
    leak_denominator = redactor_misses_total + partial_total
    analysis_recall = (
        layer_catches_total / leak_denominator if leak_denominator else None
    )

    layer_stats: dict[str, dict[str, Any]] = {}
    for name, layer_fn in layers:
        stats = getattr(layer_fn, "stats", None)
        if isinstance(stats, dict) and stats:
            layer_stats[name] = dict(stats)

    stream = classify_stream(
        canary_records,
        production_records,
        sources_seen=bool(source_counts),
    )

    summary: dict[str, Any] = {
        "batch_id": batch_stem,
        "batch_file": batch_path.name,
        "timestamp": datetime.now(UTC).isoformat(),
        "entries": len(records),
        # Canary of productie — het antwoord op "gaan deze vondsten over
        # verzonnen tekst of over echte cliëntgegevens". Zie
        # ``classify_stream``; de tellingen staan erbij zodat een gemengde
        # batch niet achter één label verdwijnt.
        "stream": stream,
        "stream_counts": {
            "canary": canary_records,
            "productie": production_records,
        },
        "sources": dict(sorted(source_counts.items())),
        "injections_seen": injections_seen,
        # Bruikbaarheid staat bewust náást de recallcijfers en niet erin:
        # het is de andere foutrichting (datum-operator-ontwerp.md §5).
        "usability": {
            "seen": usability_seen,
            "by_expect": dict(sorted(usability_by_expect.items())),
        },
        # Welke generatie(s) sjablonen deze batch injecteerde. Een reeks
        # die hierop verspringt, verspringt om die reden — niet omdat de
        # redactor slechter werd.
        "template_sets": dict(sorted(template_sets.items())),
        "injections": {
            "total": injections_seen,
            "clean": clean_total,
            "partial": partial_total,
            "missed": redactor_misses_total,
            "by_type": dict(sorted(injections_by_type.items())),
            "by_difficulty": dict(sorted(injections_by_difficulty.items())),
        },
        "injection_counts": {
            "clean": clean_total,
            "partial": partial_total,
            "missed": redactor_misses_total,
            "by_type": {
                k: dict(v) for k, v in sorted(class_by_type.items())
            },
            "by_difficulty": {
                k: dict(v) for k, v in sorted(class_by_difficulty.items())
            },
        },
        "redactor_misses": {
            "total": redactor_misses_total,
            "by_type": dict(sorted(misses_by_type.items())),
            "by_difficulty": dict(sorted(misses_by_difficulty.items())),
        },
        "redactor_partials": {
            "total": partial_total,
            "by_type": dict(sorted(partials_by_type.items())),
            "by_difficulty": dict(sorted(partials_by_difficulty.items())),
        },
        "layer_catches": {
            "total": layer_catches_total,
            "missed": catches_missed_total,
            "partial": catches_partial_total,
            "by_layer": dict(sorted(catches_by_layer.items())),
            "by_type": dict(sorted(catches_by_type.items())),
            "by_difficulty": dict(sorted(catches_by_difficulty.items())),
        },
        "residual_count": residual_count,
        # Vondsten die op de maskering van de redactor sloegen. Apart
        # geteld en niet weggegooid: het aantal zegt iets over de laag,
        # niet over de tekst.
        "masked_count": masked_count,
        # De andere foutrichting: wat de redactor wegnam, niet wat bleef.
        # Oude batches zonder ``spans`` leveren nullen — geen fout, geen
        # stille toewijzing. ``unaligned_records`` is het aantal keren dat
        # we bewust niets toekenden omdat token- en spanaantal uiteenliepen.
        "redactions": {
            "total": redaction_total,
            "unaligned_records": unaligned_records,
            "by_recognizer": dict(sorted(redactions_by_recognizer.items())),
            "by_type": dict(sorted(redactions_by_type.items())),
            "by_layer": dict(sorted(redactions_by_layer.items())),
            "by_score_bucket": {
                bucket: redactions_by_score.get(bucket, 0)
                for bucket in REDACTION_SCORE_BUCKETS
            },
        },
        # Het tijdvak waarin de redactor deze records verwerkte. Bij de
        # canary-stroom valt dat samen met de nachtrun; bij de steekproef
        # reikt het tot het eind van het bewaarvenster terug. Zonder dit
        # getal leest een pre-fix lek als een verse regressie.
        "record_window": {
            "first": min(record_timestamps) if record_timestamps else None,
            "last": max(record_timestamps) if record_timestamps else None,
        },
        "redactor_recall": redactor_recall,
        "surface_recall": surface_recall,
        "strict_recall": strict_recall,
        "analysis_recall": analysis_recall,
        "layers": [name for name, _ in layers],
    }
    if layer_stats:
        summary["layer_stats"] = layer_stats

    findings_dir.mkdir(parents=True, exist_ok=True)
    findings_path = findings_dir / f"findings-{batch_stem}.jsonl"
    summary_path = findings_dir / f"summary-{batch_stem}.json"
    _write_jsonl(findings_path, findings_out)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary["findings_path"] = str(findings_path)
    summary["summary_path"] = str(summary_path)
    return summary


def analyze_batches(
    batch_paths: list[Path],
    findings_dir: Path,
    manifest_index: dict[str, list[dict[str, Any]]],
    layers: list[tuple[str, LayerFn]],
) -> list[dict[str, Any]]:
    """Analyze every batch path; return the list of summaries."""
    return [
        analyze_batch(path, findings_dir, manifest_index, layers)
        for path in batch_paths
    ]
