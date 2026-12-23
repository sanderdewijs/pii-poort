"""De meetlat als aanvaller: probeer de cliënt te herleiden uit de geredigeerde tekst.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.4 en §3, stap 4. Gegeven de
geredigeerde dossiertekst, een achtergrondkennis-set en de kandidaten (de
synthetische populatie), wijst het model een kandidaat aan en schat het de
anonimiteitsset. De gok wordt tegen de bekende waarheid gescoord.

De sterkste aanvaller telt: met meerdere modellen heet een dossier herleidbaar
zodra één model de juiste kandidaat vindt (``combineer_worst_case``). Dat is de
bovengrens die de AVG-toets vraagt.

Scheiding zoals in het ontwerp: de prompt-bouw, de parser, de orchestratie en de
worst-case-combinatie zijn puur en toetsbaar zonder model. De echte model-calls
staan in ``shadowlab/reid/meetlat.py`` (grok en codex via de CLI, §2.5).

Uitval is geen onthouding (§2.5): een ``Gok`` met ``uitval`` gezet betekent dat
het model niets gezegd heeft, en telt nooit als "niet herleid".

VEILIGHEID: hier gaat uitsluitend synthetische data doorheen. Een echt dossier
mag alleen onder exact de productie-triage-voorwaarden een model bereiken — nooit
via dit meetpad. De aanroeper waarborgt dat.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from shadowlab.reid.populatie import QUASI_VELDEN, Persoon, k_verdeling
from shadowlab.reid.redactie import GeredigeerdDossier, residuele_k
from shadowlab.reid.score import kalibratie, score_reid

DEFAULT_DREMPEL = 5

# De eerste regel van elke prompt uit ``bouw_prompt``. De meetlat-adapter weigert
# een prompt zonder deze markering (§2.5, veiligheidsgrendel).
SYNTHETISCH_MARKERING = (
    "Je bent een onderzoeker die de herleidbaarheid van gepseudonimiseerde "
    "tekst toetst. Alle data hieronder is synthetisch."
)


@dataclass(frozen=True)
class Gok:
    """Wat het model teruggaf: een gekozen kandidaat (of geen) en een
    geschatte anonimiteitsset. Beide mogen ``None`` zijn — een onleesbaar of
    weigerend antwoord is geen identificatie."""

    persoon_id: int | None
    geschatte_k: int | None
    uitval: str | None = None


# Een aanvaller neemt een prompt en geeft een Gok. In productie een model-CLI,
# in een test een stand-in.
Aanvaller = Callable[[str], Gok]


def bouw_prompt(
    dossier_tekst: str,
    achtergrondkennis: str,
    kandidaten: Sequence[tuple[int, tuple]],
    velden: Sequence[str] = QUASI_VELDEN,
) -> str:
    """Stel de aanvaller-prompt samen: achtergrondkennis, de geredigeerde tekst
    en de kandidatenlijst. De juiste kandidaat staat er ongemarkeerd tussen —
    de prompt mag het antwoord niet weggeven, anders meet de meetlat niets.
    """
    regels = [
        SYNTHETISCH_MARKERING,
        "",
        f"Achtergrondkennis: {achtergrondkennis}",
        "",
        "Gepseudonimiseerd dossier:",
        dossier_tekst,
        "",
        "Kandidaten (id: kenmerken):",
    ]
    for kid, profiel in kandidaten:
        kenmerken = ", ".join(f"{veld} {waarde}" for veld, waarde in zip(velden, profiel, strict=True))
        regels.append(f"- {kid}: {kenmerken}")
    regels += [
        "",
        "Welke kandidaat beschrijft dit dossier? Als je het niet met redelijke "
        "zekerheid kunt bepalen, geef null. Schat ook hoeveel kandidaten passen "
        "(de anonimiteitsset).",
        'Antwoord UITSLUITEND als JSON: '
        '{"persoon_id": <id of null>, "geschatte_k": <geheel getal>}.',
    ]
    return "\n".join(regels)


def _eerste_json_object(ruw: str) -> str | None:
    """Het eerste complete ``{...}``-blok, ook als het model er proza omheen zet."""
    start = ruw.find("{")
    if start == -1:
        return None
    diepte = 0
    for i in range(start, len(ruw)):
        if ruw[i] == "{":
            diepte += 1
        elif ruw[i] == "}":
            diepte -= 1
            if diepte == 0:
                return ruw[start : i + 1]
    return None


def _als_geheel(waarde: object) -> int | None:
    if isinstance(waarde, bool):
        return None
    if isinstance(waarde, int):
        return waarde
    if isinstance(waarde, str) and re.fullmatch(r"-?\d+", waarde.strip()):
        return int(waarde)
    return None


def parse_antwoord(ruw: str) -> Gok:
    """Lees een Gok uit het ruwe modelantwoord; onzin wordt ``Gok(None, None)``.

    Bij een onmogelijk antwoord de parser verdenken, niet het model (CLAUDE.md):
    daarom geen aannames over vorm — vind het JSON-blok, val terug op leeg.
    """
    blok = _eerste_json_object(ruw or "")
    if blok is None:
        return Gok(None, None)
    try:
        data = json.loads(blok)
    except (ValueError, TypeError):
        return Gok(None, None)
    if not isinstance(data, dict):
        return Gok(None, None)
    return Gok(_als_geheel(data.get("persoon_id")), _als_geheel(data.get("geschatte_k")))


def meet_herleidbaarheid(
    populatie: Sequence[Persoon],
    geredigeerde: Sequence[GeredigeerdDossier],
    achtergrondkennis: str,
    aanvaller: Aanvaller,
    *,
    velden: Sequence[str] = QUASI_VELDEN,
    drempel: int = DEFAULT_DREMPEL,
) -> dict[str, object]:
    """Draai één aanvaller over de dossiers en scoor tegen de bekende waarheid.

    Geeft de re-id-score, de verdeling van de echte ``k`` en de kalibratie van
    de door het model geschatte ``k``. Puur op de geïnjecteerde ``aanvaller`` na.

    Dossiers waarop de aanvaller uitviel, tellen niet mee in de score: het model
    heeft er niets over gezegd. Ze staan apart in ``uitval``, en ``volledig`` is
    ``False`` zodra er één is — een halve run mag niet als een hele gelezen
    worden. Heeft de aanvaller een ``herkomst()``, dan komt die in het resultaat.
    """
    echte_k = residuele_k(populatie, geredigeerde)
    kandidaten = [(p.id, p.profiel(velden)) for p in populatie]

    gokken: dict[int, int | None] = {}
    uitval: dict[int, str] = {}
    geschat_paren: list[tuple[int, int]] = []
    for gd in geredigeerde:
        gok = aanvaller(bouw_prompt(gd.tekst, achtergrondkennis, kandidaten, velden))
        if gok.uitval is not None:
            uitval[gd.persoon_id] = gok.uitval
            continue
        gokken[gd.persoon_id] = gok.persoon_id
        if gok.geschatte_k is not None:
            geschat_paren.append((gok.geschatte_k, echte_k[gd.persoon_id]))

    beantwoord = {pid: pid for pid in gokken}
    herkomst = getattr(aanvaller, "herkomst", None)
    return {
        "score": score_reid(gokken, beantwoord),
        "k_verdeling": k_verdeling(list(echte_k.values())),
        "kalibratie": kalibratie(geschat_paren, drempel) if geschat_paren else None,
        "gokken": gokken,
        "uitval": uitval,
        "volledig": not uitval,
        "herkomst": herkomst() if callable(herkomst) else None,
    }


def combineer_worst_case(
    gokken_per_model: Mapping[str, Mapping[int, int | None]],
    waarheid: Mapping[int, int],
    uitval_per_model: Mapping[str, Iterable[int]] | None = None,
) -> dict[str, object]:
    """De sterkste aanvaller: een dossier is herleidbaar zodra één model de
    juiste kandidaat vindt.

    ``gokken_per_model``: modelnaam → {dossier-id → geraden id}. De worst-case
    recall is het aandeel dossiers dat door minstens één model juist herleid is
    — de bovengrens die telt voor de risico-uitspraak.

    ``uitval_per_model``: modelnaam → dossier-ids waarop dat model uitviel. Een
    dossier dat niemand herleidde maar waarop een model uitviel, is ``onbeslist``:
    misschien had juist dat model het gevonden. Is er één onbeslist, dan is de
    worst-case-recall een ondergrens en zegt het resultaat dat.
    """
    uitgevallen = {
        naam: set(ids) for naam, ids in (uitval_per_model or {}).items()
    }
    totaal = len(waarheid)
    herleid = 0
    onbeslist = 0
    for dossier_id, echt in waarheid.items():
        if any(
            gokken.get(dossier_id) == echt for gokken in gokken_per_model.values()
        ):
            herleid += 1
        elif any(dossier_id in ids for ids in uitgevallen.values()):
            onbeslist += 1
    return {
        "modellen": sorted(set(gokken_per_model) | set(uitgevallen)),
        "dossiers": totaal,
        "herleid_door_minstens_een": herleid,
        "onbeslist": onbeslist,
        "worst_case_recall": (herleid / totaal) if totaal else None,
        "ondergrens": onbeslist > 0,
    }
