"""Herleidbaarheidsmeting (vraag B): meet met een synthetische populatie hoe
herleidbaar de geredigeerde resttekst is.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md``. De pure delen — populatie
(met exact berekende ``k``), dossiers, redactie-overleving, de aanvaller-prompt/
parser/orchestratie en de score-functies — staan hier, zonder echte data. De
meetlat-adapters (``grok_meetlat``, ``codex_meetlat`` in ``meetlat.py``) en de
echte redactor (``standaard_redactor``) zijn dunne, gated laagjes, zodat de kern toetsbaar blijft. Hier gaat uitsluitend
synthetische data doorheen.
"""

from shadowlab.reid.aanvaller import (
    DEFAULT_DREMPEL,
    Gok,
    bouw_prompt,
    combineer_worst_case,
    meet_herleidbaarheid,
    parse_antwoord,
)
from shadowlab.reid.aggregaat import (
    append_aggregaat,
    bouw_aggregaat,
    draai_meting,
    lees_aggregaten,
)
from shadowlab.reid.dossier import Dossier, genereer_dossier, genereer_dossiers
from shadowlab.reid.meetlat import (
    CliMeetlat,
    codex_meetlat,
    grok_meetlat,
    standaard_meetlatten,
)
from shadowlab.reid.populatie import (
    QUASI_VELDEN,
    Persoon,
    anonimiteitsset,
    genereer_populatie,
    k_verdeling,
)
from shadowlab.reid.redactie import (
    GeredigeerdDossier,
    Redactor,
    beoordeel_redactie,
    redigeer_dossiers,
    regime_van,
    residuele_k,
    standaard_redactor,
)
from shadowlab.reid.score import kalibratie, score_reid

__all__ = [
    "QUASI_VELDEN",
    "Redactor",
    "CliMeetlat",
    "DEFAULT_DREMPEL",
    "Dossier",
    "GeredigeerdDossier",
    "Gok",
    "Persoon",
    "anonimiteitsset",
    "append_aggregaat",
    "beoordeel_redactie",
    "bouw_prompt",
    "bouw_aggregaat",
    "codex_meetlat",
    "combineer_worst_case",
    "draai_meting",
    "genereer_dossier",
    "genereer_dossiers",
    "genereer_populatie",
    "grok_meetlat",
    "k_verdeling",
    "kalibratie",
    "lees_aggregaten",
    "meet_herleidbaarheid",
    "parse_antwoord",
    "redigeer_dossiers",
    "regime_van",
    "residuele_k",
    "score_reid",
    "standaard_meetlatten",
    "standaard_redactor",
]
