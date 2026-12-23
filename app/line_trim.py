"""Regelgrensknip: een naamspan op een labelregel neemt de regel eronder niet mee.

Meetaanleiding: op het canary-sjabloon ``embedded_labelregel_verificatie``
verdween de medische regel onder de naam in 280 van 300 trekkingen achter het
naamtoken (``Verificatie door: Anna Zwiersen\\nKunstmatige beademing ja``):
231 keer via ``name_extend``, 49 keer via een spaCy-span over de regelgrens.
Ontwerp: ``docs/regelgrens-overredactie-ontwerp.md``.

Contract (ontwerp §3)
---------------------
Een span van de NER-laag, van elk type, die begint in de waarde van een
labelregel uit ``label_rescan.LABELS``, eindigt vóór elk regeleinde waarna
geen pure naam volgt. Een volgende regel die volledig uit een naam bestaat
(``Femke\\nZwiersen``) mag de span wel doorlopen: dat is de afgebroken naam
waarvoor ``name_extend`` het regeleinde toestaat.

Een uitzondering op "lagen zijn additief"
-----------------------------------------
Deze pas laat de redactor minder redigeren. Dat mag hier, en alleen hier,
omdat (ontwerp §4): wat geknipt wordt gemeten geen persoonsgegeven is maar de
medische inhoud waarvoor de tekst verwerkt wordt; de knip begrensd is tot de
gesloten labellijst; en ``test_geen_canary_sjabloon_gaat_meer_lekken`` per
sjabloon bewaakt dat er geen injectie bij komt die lekt.

Daarom is hij zichtbaar en faalt hij open: een geknipte span draagt
``line_trimmed`` in zijn metadata, het aantal knippen gaat naar de log, en een
fout in de knip levert de ongeknipte spans op — nooit minder redactie dan
zonder deze pas.
"""

from __future__ import annotations

import logging
import os

from presidio_analyzer import RecognizerResult

from app.label_rescan import TRIM_LABEL_LINE_RE, name_span
from app.pseudonymizer import _NER_RECOGNIZERS, _recognizer_name

logger = logging.getLogger(__name__)

_VALUE_END = ",;("


def line_trim_enabled() -> bool:
    """Lees ``PII_LINE_TRIM_ENABLED`` (default aan).

    Een eigen schakelaar, los van ``PII_LABEL_RESCAN_ENABLED``: blijkt de knip
    ergens te lekken, dan moet hij uit kunnen zonder dat het gat uit de
    labelregel-namen weer opengaat.
    """
    return os.environ.get("PII_LINE_TRIM_ENABLED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def starts_in_label_value(text: str, pos: int) -> bool:
    """Ligt ``pos`` in de waarde van een labelregel uit de gesloten lijst?"""
    line_start = text.rfind("\n", 0, pos) + 1
    match = TRIM_LABEL_LINE_RE.match(text, line_start)
    return match is not None and match.start("value") <= pos


def line_is_only_a_name(text: str, newline: int) -> bool:
    """Bestaat de regel na ``newline`` volledig uit een naam?

    Gemeten tot het eerste ``,``, ``;`` of ``(``: ``Zwiersen, geb. 1968`` is
    een naam gevolgd door iets anders, en die naam hoort bij de vorige regel.
    """
    start = newline + 1
    end = text.find("\n", start)
    end = len(text) if end < 0 else end
    for sep in _VALUE_END:
        cut = text.find(sep, start, end)
        if cut >= 0:
            end = cut
    value = text[start:end].strip().rstrip(".").rstrip()
    if not value:
        return False
    value_start = text.index(value, start)
    span = name_span(text, value_start, value_start + len(value))
    return span is not None and span == (value_start, value_start + len(value))


def trimmed_end(text: str, start: int, end: int) -> int:
    """Nieuw eindpunt voor de span ``text[start:end]``; ``end`` als er niets te knippen is."""
    pos = start
    while True:
        newline = text.find("\n", pos, end)
        if newline < 0:
            return end
        if not line_is_only_a_name(text, newline):
            cut = newline
            while cut > start and text[cut - 1] in " \t\r":
                cut -= 1
            return cut
        pos = newline + 1


def trim_line_spans(text: str, results: list[RecognizerResult]) -> list[RecognizerResult]:
    """Knip NER-spans op een labelregel af aan het regeleinde. Faalt open.

    Welke spans NER zijn, bepaalt dezelfde tabel als in ``select_spans``:
    ``_NER_RECOGNIZERS``, en een onbekende recognizer telt als NER.
    """
    try:
        return _trim(text, results)
    except Exception:  # noqa: BLE001 — fail open is hier het contract
        logger.warning("line_trim faalde; spans ongeknipt doorgegeven", exc_info=True)
        return results


def _trim(text: str, results: list[RecognizerResult]) -> list[RecognizerResult]:
    out: list[RecognizerResult] = []
    trimmed = 0
    for result in results:
        recognizer = _recognizer_name(result)
        is_ner = recognizer in _NER_RECOGNIZERS or recognizer == "unknown"
        if (
            not is_ner
            or "\n" not in text[result.start : result.end]
            or not starts_in_label_value(text, result.start)
        ):
            out.append(result)
            continue
        new_end = trimmed_end(text, result.start, result.end)
        if new_end == result.end or new_end <= result.start:
            out.append(result)
            continue
        metadata = dict(result.recognition_metadata or {})
        metadata.setdefault("recognizer_name", recognizer)
        metadata["line_trimmed"] = True
        metadata["original_end"] = result.end
        out.append(
            RecognizerResult(
                entity_type=result.entity_type,
                start=result.start,
                end=new_end,
                score=result.score,
                analysis_explanation=result.analysis_explanation,
                recognition_metadata=metadata,
            )
        )
        trimmed += 1
    if trimmed:
        logger.info("line_trim: %d span(s) geknipt aan de regelgrens", trimmed)
    return out
