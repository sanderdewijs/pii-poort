"""
Optional GLiNER NER recognizer for Dutch free text.

Thin subclass of Presidio's ``GLiNERRecognizer`` with probe-derived defaults
from a calibration run against our golden corpus:

- **Threshold 0.6** (env ``PII_GLINER_THRESHOLD``): real entities scored
  0.74–1.00; common false positives like "Als kind" (0.54) and bare "ik"
  (0.55) fall below.
- **No ``location`` label**: cities are already covered by spaCy; the
  location label flags hospital names (e.g. UMCG @ 0.82) that our corpus
  gates as must-stay-clean negatives.
- **Denylist post-filter**: pronouns and role nouns still score high
  ("Ik" = person 0.94); drop those and any span shorter than 2 characters.

Import is intentionally lazy — this module is not re-exported from
``app.recognizers`` so the service image stays torch/gliner-free unless
``PII_GLINER_ENABLED`` is set.
"""

from __future__ import annotations

import os

from presidio_analyzer import RecognizerResult
from presidio_analyzer.nlp_engine import NlpArtifacts
from presidio_analyzer.predefined_recognizers import GLiNERRecognizer

# GLiNER label → Presidio entity. Deliberately omits "location".
GLINER_ENTITY_MAPPING: dict[str, str] = {
    "person": "PERSON",
    "address": "ADDRESS",
    "postal code": "NL_POSTCODE",
    "phone number": "NL_PHONE",
    "email": "EMAIL_ADDRESS",
    "date of birth": "DATE_TIME",
    "social security number": "NL_BSN",
}

# Case-insensitive match against stripped span text (stored lowercased).
GLINER_DENYLIST: frozenset[str] = frozenset(
    {
        "ik",
        "mij",
        "mijn",
        "wij",
        "we",
        "ons",
        "onze",
        "u",
        "jij",
        "je",
        "hij",
        "zij",
        "ze",
        "hem",
        "haar",
        "men",
        "iemand",
        "als kind",
        "kind",
        "kinderen",
        "zoon",
        "dochter",
        "moeder",
        "vader",
        "zus",
        "broer",
        "partner",
        "vrouw",
        "man",
        "buurvrouw",
        "buurman",
        "huisarts",
        "dokter",
        "arts",
        "specialist",
        "verpleegkundige",
        "cliënt",
        "client",
        "patiënt",
        "patient",
        "ziekenhuis",
        "praktijk",
        "apotheek",
    }
)

DEFAULT_GLINER_MODEL = "urchade/gliner_multi_pii-v1"
DEFAULT_GLINER_THRESHOLD = 0.6
MIN_SPAN_LENGTH = 2


def gliner_threshold() -> float:
    """Read ``PII_GLINER_THRESHOLD``; invalid values fall back to 0.6."""
    raw = os.environ.get("PII_GLINER_THRESHOLD", str(DEFAULT_GLINER_THRESHOLD))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return DEFAULT_GLINER_THRESHOLD


def gliner_model_name() -> str:
    return os.environ.get("PII_GLINER_MODEL", DEFAULT_GLINER_MODEL).strip() or DEFAULT_GLINER_MODEL


def filter_denylist_results(
    results: list[RecognizerResult],
    text: str,
    denylist: frozenset[str] | None = None,
    min_length: int = MIN_SPAN_LENGTH,
) -> list[RecognizerResult]:
    """Drop spans that are too short or match the pronoun/role denylist.

    Matching is case-insensitive on stripped span text. Exposed as a pure
    function so unit tests can exercise it without loading the model.
    """
    blocked = denylist if denylist is not None else GLINER_DENYLIST
    kept: list[RecognizerResult] = []
    for result in results:
        span = text[result.start : result.end]
        stripped = span.strip()
        if len(stripped) < min_length:
            continue
        if stripped.casefold() in blocked:
            continue
        kept.append(result)
    return kept


class DutchGLiNERRecognizer(GLiNERRecognizer):
    """Dutch-tuned GLiNER wrapper with denylist post-filter.

    See module docstring for the probe-derived threshold, mapping, and
    denylist rationale.
    """

    def __init__(self) -> None:
        super().__init__(
            name="DutchGLiNERRecognizer",
            supported_language="nl",
            model_name=gliner_model_name(),
            entity_mapping=dict(GLINER_ENTITY_MAPPING),
            threshold=gliner_threshold(),
            map_location="cpu",
        )

    def analyze(
        self,
        text: str,
        entities: list[str],
        nlp_artifacts: NlpArtifacts | None = None,
    ) -> list[RecognizerResult]:
        # Parent ``__create_input_labels`` mutates ``gliner_labels`` and appends
        # any Presidio entity type not in our mapping (LOCATION, ORGANIZATION,
        # …) when the analyzer asks for the full supported set. That reintroduces
        # hospital-name FPs (UMCG/Isala) the probe deliberately avoided by
        # omitting the "location" label. Scope labels + requested entities to
        # our mapping only, and reset labels every call in case of prior mutation.
        self.gliner_labels = list(self.model_to_presidio_entity_mapping.keys())
        supported = set(self.supported_entities)
        if entities:
            scoped = [e for e in entities if e in supported]
            if not scoped:
                return []
        else:
            scoped = list(supported)
        results = super().analyze(
            text=text, entities=scoped, nlp_artifacts=nlp_artifacts
        )
        # Undo any residual mutation from the parent helper.
        self.gliner_labels = list(self.model_to_presidio_entity_mapping.keys())
        return filter_denylist_results(results, text)
