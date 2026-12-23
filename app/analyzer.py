"""
Presidio AnalyzerEngine setup with the Dutch spaCy NLP backbone and our
custom Dutch recognizers attached.
"""

from __future__ import annotations

import os
from functools import lru_cache

from presidio_analyzer import AnalyzerEngine, RecognizerRegistry, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngineProvider

from app.caps_rescan import caps_rescan_enabled, rescan_caps
from app.field_rescan import field_rescan_enabled, rescan_fields
from app.initials_rescan import initials_rescan_enabled, rescan_initials
from app.label_rescan import (
    label_rescan_enabled,
    rescan_labels,
    rescan_salutations,
    salutation_rescan_enabled,
)
from app.line_trim import line_trim_enabled, trim_line_spans
from app.lower_rescan import lower_rescan_enabled, rescan_lowercase
from app.name_extend import extend_person_spans, name_extend_enabled
from app.recognizers import (
    DutchBSNRecognizer,
    DutchEmailRecognizer,
    DutchIBANRecognizer,
    DutchKVKRecognizer,
    DutchPhoneRecognizer,
    DutchPolisRecognizer,
    DutchPostcodeRecognizer,
    DutchRSINRecognizer,
    DutchStreetAddressRecognizer,
)
from app.urldecode_rescan import rescan_urlencoded, urldecode_rescan_enabled

NLP_CONFIG = {
    "nlp_engine_name": "spacy",
    "models": [{"lang_code": "nl", "model_name": "nl_core_news_lg"}],
}

DUPLICATE_PREDEFINED_RECOGNIZERS = ("IbanRecognizer",)
"""Voorgedefinieerde recognizers die een eigen variant dubbelop doen.

Alleen namen waarvan een eigen recognizer de volledige dekking overneemt —
niet elke overlap hoort hier. ``PhoneRecognizer``/``PHONE_NUMBER`` staat er
bewust níet in: die vangt buitenlandse nummers die ``DutchPhoneRecognizer``
niet kent, dus daar zou verwijderen recall kosten.
"""


def redact_date_time_enabled() -> bool:
    return os.environ.get("REDACT_DATE_TIME", "true").strip().lower() in {"1", "true", "yes"}


def gliner_enabled() -> bool:
    """Optional GLiNER NER layer (``PII_GLINER_ENABLED``, default false).

    Not cached on its own, but ``get_analyzer`` is ``lru_cached`` — flipping
    the env after the first analyzer build has no effect (same as NLP config).
    """
    return os.environ.get("PII_GLINER_ENABLED", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def score_threshold() -> float:
    """Minimum Presidio score for a candidate to be kept (``result.score >=``).

    Reads ``PII_SCORE_THRESHOLD``; default 0.4. Invalid values fall back to
    0.4 so a typo never disables filtering entirely. Not cached: tests (and
    operators) may change the env var between calls.
    """
    raw = os.environ.get("PII_SCORE_THRESHOLD", "0.4")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.4


@lru_cache(maxsize=1)
def get_analyzer() -> AnalyzerEngine:
    """
    Build the AnalyzerEngine once per process. spaCy model load is the
    expensive part (~1s) and we don't want to repeat it per request.
    """
    nlp_engine = NlpEngineProvider(nlp_configuration=NLP_CONFIG).create_engine()

    registry = RecognizerRegistry(supported_languages=["nl"])
    registry.load_predefined_recognizers(languages=["nl"])

    # Onze DutchIBANRecognizer ís de voorgedefinieerde IbanRecognizer, alleen
    # met NL_IBAN als type. Laat je het origineel staan, dan claimen twee
    # recognizers dezelfde span met dezelfde score en beslist de toevallige
    # volgorde welk type in de vault belandt. Zie app/recognizers/nl_iban.py.
    for name in DUPLICATE_PREDEFINED_RECOGNIZERS:
        registry.remove_recognizer(name)

    for recognizer in (
        DutchBSNRecognizer(),
        DutchIBANRecognizer(),
        DutchPostcodeRecognizer(),
        DutchPhoneRecognizer(),
        DutchKVKRecognizer(),
        DutchRSINRecognizer(),
        DutchPolisRecognizer(),
        DutchEmailRecognizer(),
        DutchStreetAddressRecognizer(),
    ):
        registry.add_recognizer(recognizer)

    if gliner_enabled():
        try:
            import gliner  # noqa: F401

            from app.recognizers.nl_gliner import DutchGLiNERRecognizer
        except ImportError as exc:
            raise RuntimeError(
                "PII_GLINER_ENABLED is set but the gliner package could not be "
                "imported. Install the optional dependency: "
                "pip install -r requirements-gliner.txt"
            ) from exc
        registry.add_recognizer(DutchGLiNERRecognizer())

    return AnalyzerEngine(
        registry=registry,
        nlp_engine=nlp_engine,
        supported_languages=["nl"],
    )


def analyze_text(
    analyzer: AnalyzerEngine,
    text: str,
    entities: list[str] | None,
    threshold: float | None = None,
) -> list[RecognizerResult]:
    """Analyseer ``text`` en vul aan met de hoofdletter-herscan.

    Het enige punt waar het redactiepad de analyzer aanroept, zodat elke
    ingang (``/v1/pseudonymize``, ``/v1/analyze``, de golden-corpus-evaluatie)
    dezelfde lagen ziet. Vondsten uit beide rondes gaan ongefilterd naar
    ``select_spans``; dubbele of overlappende spans lost de overlap-resolutie
    daar al op.
    """
    resolved = score_threshold() if threshold is None else threshold
    results = analyzer.analyze(
        text=text,
        language="nl",
        entities=entities,
        score_threshold=resolved,
    )
    if caps_rescan_enabled():
        results = [*results, *rescan_caps(analyzer, text, entities, resolved)]
    if initials_rescan_enabled():
        # Vóór de naam-uitbreiding, zodat een naam die pas hier gevonden wordt
        # daarna alsnog zijn achternaam mee kan krijgen — dezelfde volgorde-
        # afweging als bij de kapitaal-herscan hierboven.
        results = [*results, *rescan_initials(analyzer, text, entities, resolved)]
    if lower_rescan_enabled():
        # Vóór de naam-uitbreiding (samengestelde-namen-ontwerp.md §4). Kost een
        # tweede spaCy-ronde, maar alleen als er een voornaam in kleine letters
        # staat.
        results = [*results, *rescan_lowercase(analyzer, text, entities, resolved)]
    if field_rescan_enabled():
        # Vóór de naam-uitbreiding (samengestelde-namen-ontwerp.md §4). De
        # uitbreiding stopt op het afsluitende aanhalingsteken, dus de span
        # blijft binnen de veldwaarde.
        results = [*results, *rescan_fields(text, entities, resolved)]
    if name_extend_enabled():
        # Ná de kapitaal-herscan, zodat ook díe vondsten hun achternaam
        # meekrijgen.
        results = [*results, *extend_person_spans(text, results)]
    if label_rescan_enabled():
        # Ná de naam-uitbreiding: liep hij ervoor, dan zou name_extend de
        # labelspan alsnog over het regeleinde heen uitbreiden. Deze pas
        # stopt bewust aan het einde van de regel.
        results = [*results, *rescan_labels(text, entities, resolved)]
    if salutation_rescan_enabled():
        # Om dezelfde reden ná de naam-uitbreiding: de naam eindigt op de regel
        # waar de aanspreekvorm staat.
        results = [*results, *rescan_salutations(text, entities, resolved)]
    if urldecode_rescan_enabled():
        # Zelfstandig: deze herscan doet zijn eigen naam-uitbreiding, want
        # die moet op de gedecodeerde kopie draaien en niet op het origineel.
        results = [*results, *rescan_urlencoded(analyzer, text, entities, resolved)]
    if line_trim_enabled():
        # Als laatste: de knip moet ook de spans zien die name_extend en de
        # herscans hebben toegevoegd. Het is de enige stap die spans korter
        # maakt; zie docs/regelgrens-overredactie-ontwerp.md §4.
        results = trim_line_spans(text, results)
    return results


def filter_entities(
    analyzer: AnalyzerEngine,
    entity_types: list[str] | None,
    excluded_entity_types: list[str] | None = None,
) -> list[str] | None:
    """
    Compose the allow-list handed to ``AnalyzerEngine.analyze(entities=...)``.
    Presidio itself has no deny-list concept (``analyze()`` only accepts an
    allow-list, defaulting to ``get_supported_entities()`` when ``None``), so
    exclusion here means "the full registered set minus excluded", using the
    analyzer's own ``get_supported_entities()`` as ground truth rather than a
    hand-maintained entity list, which can drift from what's actually
    registered (e.g. extra language-agnostic Presidio recognizers).

    Unknown/misspelled names in ``excluded_entity_types`` are silently
    ignored — they simply match nothing in the set-difference, the same way
    an unrecognized name in ``entity_types`` just never matches anything.
    """
    if entity_types is None and not excluded_entity_types and redact_date_time_enabled():
        return None

    base = entity_types if entity_types is not None else analyzer.get_supported_entities(language="nl")

    if not redact_date_time_enabled():
        base = [e for e in base if e != "DATE_TIME"]

    if excluded_entity_types:
        excluded = set(excluded_entity_types)
        base = [e for e in base if e not in excluded]

    return base
