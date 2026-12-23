"""
Glue between the detection layers and the Vault (which stores the
original values keyed by deterministic tokens).

Three layers produce candidate spans, in strict priority order:

1. ``manifest`` — caller-supplied known entities. The caller already
   *knows* these strings are PII, so nothing may override them.
2. ``regex``    — Presidio PatternRecognizers (BSN, IBAN, e-mail, ...).
   Deterministic, but discovered rather than declared.
3. ``ner``      — spaCy statistical models. Probabilistic, so it may
   only fill gaps the layers above left open.

Overlap is resolved by that priority *first* and confidence second. That
is the whole point of the ordering: a long fuzzy NER span must never
swallow a precise manifest hit and leave the known name standing in the
output.

When a lower-priority (or same-layer loser) candidate *partially* overlaps
already-kept spans, it is trimmed rather than discarded: non-overlapping
remainders re-enter the competition so e.g. an ADDRESS around a winning
NL_POSTCODE still redacts "Kerkstraat 8" and "Amersfoort".

``redacted_text`` is built by substituting spans right-to-left so
positions don't shift mid-loop.
"""

from __future__ import annotations

import heapq
import re
from dataclasses import dataclass

from presidio_analyzer import RecognizerResult

from app.manifest import ManifestMatch
from app.vault import Vault

# Pseudonymization token shape — shared by restore, shadowlab masking, and
# /v1/verify. Keep the pattern in lockstep across those call sites.
TOKEN_PATTERN = re.compile(r"<([A-Z][A-Z0-9_]*_[0-9a-f]{4,16})>")

LAYER_MANIFEST = "manifest"
LAYER_REGEX = "regex"
LAYER_NER = "ner"

_LAYER_PRIORITY = {LAYER_MANIFEST: 0, LAYER_REGEX: 1, LAYER_NER: 2}

# Stripped from the edges of trimmed remainder ranges (not from intact
# winners). Includes whitespace and common address/list separators.
_REMAINDER_EDGE_STRIP = frozenset(" \t\n\r,;:.-/")
_MIN_REMAINDER_LEN = 3

# Presidio recognizers backed by a statistical NLP engine rather than a
# pattern. Anything we cannot identify is treated as NER — the lowest
# priority is the safe default for an unknown, possibly fuzzy source.
_NER_RECOGNIZERS = {
    "SpacyRecognizer",
    "StanzaRecognizer",
    "TransformersRecognizer",
    "DutchGLiNERRecognizer",
    "GLiNERRecognizer",
    # Not a recognizer but a post-pass over NER spans (app/name_extend.py).
    # It must inherit the NER priority: the extension is positional
    # guesswork, and regex priority would let it outrank every real
    # pattern match.
    "PersonSpanExtender",
    "PersonSpanExtenderLeft",
    # Second spaCy pass over a length-preserving decoded copy
    # (app/urldecode_rescan.py) — still NER, same reasoning.
    "UrlDecodeRescan",
    # Positional pass over label lines (app/label_rescan.py): the name is
    # inferred from where it stands, not recognised — NER priority.
    "LabelLineRescan",
    # Positional passes from docs/samengestelde-namen-ontwerp.md §4: a name as
    # a JSON/logfmt field value (app/field_rescan.py) and after a salutation
    # (app/label_rescan.py). Inferred from position, so NER priority.
    "FieldRescan",
    "SalutationRescan",
    # Second spaCy pass over a copy with lowercase names capitalised
    # (app/lower_rescan.py) — still NER, same reasoning as UrlDecodeRescan.
    "LowerRescan",
}

MANIFEST_SCORE = 1.0


@dataclass
class Candidate:
    """A span proposed by one layer, before overlap resolution."""

    start: int
    end: int
    entity_type: str
    score: float
    layer: str
    recognizer: str
    vault_value: str
    """Value stored in the vault. For manifest hits this is the entry's
    canonical form, so every alias of one party shares a single token; for
    the other layers it is the matched text itself."""


@dataclass
class PseudonymizedSpan:
    start: int
    end: int
    type: str
    token: str
    score: float
    recognizer: str
    layer: str


def select_spans(
    text: str,
    analyzer_results: list[RecognizerResult],
    manifest_matches: list[ManifestMatch] | None = None,
) -> list[Candidate]:
    """
    Merge every layer's candidates and resolve overlap by layer priority.
    Returned candidates are non-overlapping and sorted by position.
    """
    candidates = [
        *(_from_manifest(m) for m in manifest_matches or []),
        *(_from_analyzer(r, text) for r in analyzer_results),
    ]
    return _select_non_overlapping(candidates, text)


def pseudonymize_text(
    text: str,
    vault_id: str,
    analyzer_results: list[RecognizerResult],
    vault: Vault,
    manifest_matches: list[ManifestMatch] | None = None,
) -> tuple[str, list[PseudonymizedSpan]]:
    """
    Returns ``(redacted_text, spans)`` where each span carries the token
    written into the vault. Spans are returned in original-position order
    even though substitution happens in reverse.
    """
    selected = select_spans(text, analyzer_results, manifest_matches)
    if not selected:
        return text, []

    spans: list[PseudonymizedSpan] = []
    for candidate in selected:
        token_body = vault.assign(vault_id, candidate.entity_type, candidate.vault_value)
        spans.append(
            PseudonymizedSpan(
                start=candidate.start,
                end=candidate.end,
                type=candidate.entity_type,
                token=token_body,
                score=candidate.score,
                recognizer=candidate.recognizer,
                layer=candidate.layer,
            )
        )

    return _rebuild(text, spans), spans


def _from_manifest(match: ManifestMatch) -> Candidate:
    return Candidate(
        start=match.start,
        end=match.end,
        entity_type=match.entity_type,
        score=MANIFEST_SCORE,
        layer=LAYER_MANIFEST,
        recognizer="manifest",
        vault_value=match.canonical,
    )


def _from_analyzer(result: RecognizerResult, text: str) -> Candidate:
    recognizer = _recognizer_name(result)
    is_ner = recognizer in _NER_RECOGNIZERS or recognizer == "unknown"
    return Candidate(
        start=result.start,
        end=result.end,
        entity_type=result.entity_type,
        score=result.score,
        layer=LAYER_NER if is_ner else LAYER_REGEX,
        recognizer=recognizer,
        vault_value=text[result.start : result.end],
    )


def _recognizer_name(result: RecognizerResult) -> str:
    if result.analysis_explanation:
        return result.analysis_explanation.recognizer
    if result.recognition_metadata:
        return result.recognition_metadata.get("recognizer_name", "unknown")
    return "unknown"


def _candidate_sort_key(c: Candidate) -> tuple[int, float, int, int]:
    """Priority key: lower layer ordinal, higher score, longer span, earlier start."""
    return (
        _LAYER_PRIORITY[c.layer],
        -c.score,
        -(c.end - c.start),
        c.start,
    )


def _select_non_overlapping(
    candidates: list[Candidate], text: str
) -> list[Candidate]:
    """
    Greedy selection over a priority ordering: manifest first, then regex,
    then NER; within a layer the higher score wins, and equal scores are
    broken by the longer span (so "J. de Boer" beats a bare "Boer").

    Overlap handling (trim, not discard): when a candidate collides with
    already-kept span(s), subtract those ranges and re-queue each cleaned
    remainder (≥3 chars after stripping edge whitespace/separators). The
    remainder inherits entity_type/score/layer/recognizer; ``vault_value``
    is the remainder's own text so the minted token maps to what was
    actually replaced.

    Re-insertion uses a min-heap keyed by the same sort tuple. Length
    changes after a trim, so a simple one-pass list would process
    remainders out of priority order relative to not-yet-seen candidates;
    the heap re-orders them correctly. A remainder that later collides
    with a subsequently kept span is trimmed again by the same loop —
    no recursion, no depth limit.

    Manifest spans are never trimmed by lower layers: they sort first and
    are kept intact before regex/ner candidates are considered.
    """
    # (sort_key, seq, candidate) — seq makes the heap item totally ordered
    # without comparing Candidate objects.
    heap: list[tuple[tuple[int, float, int, int], int, Candidate]] = []
    seq = 0
    for candidate in candidates:
        heapq.heappush(heap, (_candidate_sort_key(candidate), seq, candidate))
        seq += 1

    kept: list[Candidate] = []
    while heap:
        _, _, candidate = heapq.heappop(heap)
        if not _overlaps_any(candidate, kept):
            kept.append(candidate)
            continue

        for rem in _trimmed_remainders(candidate, kept, text):
            heapq.heappush(heap, (_candidate_sort_key(rem), seq, rem))
            seq += 1

    return sorted(kept, key=lambda c: c.start)


def _overlaps_any(candidate: Candidate, selected: list[Candidate]) -> bool:
    return any(
        not (candidate.end <= other.start or candidate.start >= other.end)
        for other in selected
    )


def _free_ranges(
    start: int, end: int, kept: list[Candidate]
) -> list[tuple[int, int]]:
    """Intervals in ``[start, end)`` not covered by any kept span."""
    blockers = sorted(
        (
            (other.start, other.end)
            for other in kept
            if not (other.end <= start or other.start >= end)
        ),
        key=lambda pair: pair[0],
    )
    free: list[tuple[int, int]] = []
    cursor = start
    for b_start, b_end in blockers:
        if b_start > cursor:
            free.append((cursor, min(b_start, end)))
        cursor = max(cursor, b_end)
        if cursor >= end:
            break
    if cursor < end:
        free.append((cursor, end))
    return free


def _clean_remainder_range(
    text: str, start: int, end: int
) -> tuple[int, int] | None:
    """Strip edge whitespace/separators; drop if shorter than min length."""
    while start < end and text[start] in _REMAINDER_EDGE_STRIP:
        start += 1
    while end > start and text[end - 1] in _REMAINDER_EDGE_STRIP:
        end -= 1
    if end - start < _MIN_REMAINDER_LEN:
        return None
    return start, end


def _trimmed_remainders(
    candidate: Candidate, kept: list[Candidate], text: str
) -> list[Candidate]:
    """Non-overlapping cleaned slices of ``candidate`` after subtracting kept."""
    remainders: list[Candidate] = []
    for raw_start, raw_end in _free_ranges(candidate.start, candidate.end, kept):
        cleaned = _clean_remainder_range(text, raw_start, raw_end)
        if cleaned is None:
            continue
        r_start, r_end = cleaned
        remainders.append(
            Candidate(
                start=r_start,
                end=r_end,
                entity_type=candidate.entity_type,
                score=candidate.score,
                layer=candidate.layer,
                recognizer=candidate.recognizer,
                vault_value=text[r_start:r_end],
            )
        )
    return remainders


def _rebuild(text: str, spans: list[PseudonymizedSpan]) -> str:
    """Substitute spans right-to-left so earlier indices stay valid."""
    out = text
    for span in sorted(spans, key=lambda s: s.start, reverse=True):
        out = out[: span.start] + f"<{span.token}>" + out[span.end :]
    return out


def mask_tokens(text: str) -> str:
    """Replace ``<TYPE_hex>`` tokens with same-length ``#`` fillers.

    Independent scanners (``/v1/verify``, shadowlab layers) then never trip
    over the redactor's own tokens, while every span offset still refers to
    the original redacted text.
    """

    def repl(match: re.Match[str]) -> str:
        return "#" * len(match.group(0))

    return TOKEN_PATTERN.sub(repl, text)


def restore_text(text: str, vault_id: str, vault: Vault) -> str:
    """Replace all ``<TYPE_xxxxxx>`` tokens in ``text`` with their original
    values from the vault. Unknown tokens are left as-is so partial
    failures don't silently corrupt the output."""

    def repl(match: re.Match[str]) -> str:
        token_body = match.group(1)
        original = vault.lookup(vault_id, token_body)
        return original if original is not None else match.group(0)

    return TOKEN_PATTERN.sub(repl, text)
