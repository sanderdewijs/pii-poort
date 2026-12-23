"""Duurzaam aggregaat en volledige pijplijn voor de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §3.1. Alleen de
geaggregeerde maten mogen ``reid.jsonl`` bereiken. Daarom bouwt deze module het
record veld voor veld op; de modelgokken, dossier-id's en uitval per dossier
worden niet eerst geserialiseerd om ze daarna weer te proberen verwijderen.

De orchestratie accepteert een redactor en benoemde meetlatten als parameters.
Daardoor is de hele pijplijn zonder Presidio of echte modelaanroepen te toetsen.
Ook hier gaat uitsluitend synthetische data doorheen.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from shadowlab.reid.aanvaller import (
    DEFAULT_DREMPEL,
    Aanvaller,
    combineer_worst_case,
    meet_herleidbaarheid,
)
from shadowlab.reid.dossier import genereer_dossiers
from shadowlab.reid.populatie import genereer_populatie
from shadowlab.reid.redactie import (
    REGIME_SLEUTELS,
    RedactFn,
    redigeer_dossiers,
    regime_van,
    standaard_redactor,
)
from shadowlab.report import REID_FILENAME

_SCORE_SLEUTELS = ("dossiers", "pogingen", "raak", "precisie", "recall")
_KALIBRATIE_SLEUTELS = (
    "n",
    "drempel",
    "geschat_herleidbaar",
    "echt_herleidbaar",
    "eens",
    "overeenstemming",
)
_HERKOMST_SLEUTELS = (
    "meetlat",
    "cli",
    "cli_versie",
    "model_gevraagd",
    "model_gerapporteerd",
    "aanroepen",
    "uitval",
    "kosten_usd",
)
_WORST_CASE_SLEUTELS = (
    "modellen",
    "dossiers",
    "herleid_door_minstens_een",
    "onbeslist",
    "worst_case_recall",
    "ondergrens",
)


def _selecteer(bron: Mapping[str, Any], sleutels: tuple[str, ...]) -> dict[str, Any]:
    """Kopieer alleen contractvelden, omdat onbekende modeldata niet duurzaam mag worden."""
    return {sleutel: bron[sleutel] for sleutel in sleutels if sleutel in bron}


def _uitvaltellingen(resultaat: Mapping[str, Any]) -> dict[str, int]:
    uitval = resultaat.get("uitval")
    if not isinstance(uitval, Mapping):
        return {}
    return dict(sorted(Counter(str(reden) for reden in uitval.values()).items()))


def _veilige_herkomst(naam: str, resultaat: Mapping[str, Any]) -> dict[str, Any]:
    ruwe_herkomst = resultaat.get("herkomst")
    herkomst = (
        _selecteer(ruwe_herkomst, _HERKOMST_SLEUTELS)
        if isinstance(ruwe_herkomst, Mapping)
        else {}
    )
    # Stand-ins hoeven geen herkomst() te hebben. Ook dan moet uitval als
    # telling bewaard blijven, niet als dossier-id -> reden.
    herkomst.setdefault("meetlat", naam)
    herkomst.setdefault("aanroepen", int(resultaat.get("score", {}).get("dossiers", 0)))
    herkomst_uitval = herkomst.get("uitval")
    is_telling = isinstance(herkomst_uitval, Mapping) and all(
        isinstance(reden, str)
        and isinstance(aantal, int)
        and not isinstance(aantal, bool)
        and aantal >= 0
        for reden, aantal in herkomst_uitval.items()
    )
    herkomst["uitval"] = (
        dict(sorted(herkomst_uitval.items()))
        if is_telling
        else _uitvaltellingen(resultaat)
    )
    return herkomst


def bouw_aggregaat(
    resultaten: Mapping[str, Mapping[str, Any]],
    worst_case: Mapping[str, Any],
    *,
    n: int,
    seed: int,
    achtergrondkennis: str,
    drempel: int = DEFAULT_DREMPEL,
    gemeten_op: date | str | None = None,
    regime: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Bouw het persistente §3.1-record uit tijdelijke meetlatresultaten.

    ``regime`` komt van de redactor (``regime_van``); ontbreekt het, dan staat
    er ``None`` — "onbekend" — en geen aangenomen productieregime.

    ``resultaten`` mag de interne ``gokken`` en uitval per dossier bevatten;
    deze functie neemt die bewust niet over. De echte ``k``-verdeling is voor
    alle meetlatten gelijk en wordt eenmaal, op recordniveau, bewaard.
    """
    if not resultaten:
        raise ValueError("minstens één meetlatresultaat is vereist")

    eerste = next(iter(resultaten.values()))
    k_resultaat = eerste.get("k_verdeling")
    k_verdeling = dict(k_resultaat) if isinstance(k_resultaat, Mapping) else {}
    datum = gemeten_op or date.today()
    datumtekst = datum.isoformat() if isinstance(datum, date) else str(datum)

    meetlatten: list[dict[str, Any]] = []
    for naam, resultaat in resultaten.items():
        score = resultaat.get("score")
        kalibratie = resultaat.get("kalibratie")
        meetlatten.append(
            {
                "herkomst": _veilige_herkomst(naam, resultaat),
                "score": _selecteer(score, _SCORE_SLEUTELS)
                if isinstance(score, Mapping)
                else {},
                "kalibratie": _selecteer(kalibratie, _KALIBRATIE_SLEUTELS)
                if isinstance(kalibratie, Mapping)
                else None,
                "volledig": bool(resultaat.get("volledig", False)),
            }
        )

    volledig = all(item["volledig"] for item in meetlatten)
    return {
        "schema": 1,
        "gemeten_op": datumtekst,
        "populatie": {"n": n, "seed": seed},
        "regime": _selecteer(regime, REGIME_SLEUTELS) if regime is not None else None,
        "achtergrondkennis": achtergrondkennis,
        "drempel": drempel,
        "dossiers": int(worst_case.get("dossiers", n)),
        "k_verdeling": k_verdeling,
        "meetlatten": meetlatten,
        "worst_case": _selecteer(worst_case, _WORST_CASE_SLEUTELS),
        "volledig": volledig,
    }


def append_aggregaat(report_dir: Path, record: Mapping[str, Any]) -> Path:
    """Voeg één aggregaatregel toe; dossiermateriaal hoort nooit in ``record``."""
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / REID_FILENAME
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(dict(record), ensure_ascii=False, sort_keys=True) + "\n")
    return path


def lees_aggregaten(report_dir: Path) -> list[dict[str, Any]]:
    """Lees alle duurzame re-id-records; een nog niet gemeten map is leeg."""
    path = report_dir / REID_FILENAME
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for regel in handle:
            if regel.strip():
                records.append(json.loads(regel))
    return records


def draai_meting(
    *,
    n: int,
    seed: int,
    achtergrondkennis: str,
    meetlatten: Mapping[str, Aanvaller],
    drempel: int = DEFAULT_DREMPEL,
    redact_fn: RedactFn | None = None,
    gemeten_op: date | str | None = None,
) -> dict[str, Any]:
    """Draai populatie -> dossiers -> redactie -> meetlatten -> worst case.

    De injectiepunten zijn er vanwege de datagrens en de kosten: guardtests
    gebruiken een naamvervanger en gewone Python-callables, terwijl de CLI de
    echte redactor en de twee blinde modeladapters meegeeft.
    """
    if not meetlatten:
        raise ValueError("minstens één meetlat is vereist")
    if drempel < 1:
        raise ValueError("drempel moet minstens 1 zijn")

    populatie = genereer_populatie(n, seed=seed)
    dossiers = genereer_dossiers(populatie, seed=seed)
    redactor = redact_fn if redact_fn is not None else standaard_redactor()
    geredigeerde = redigeer_dossiers(dossiers, redactor)

    resultaten: dict[str, dict[str, Any]] = {}
    for naam, meetlat in meetlatten.items():
        resultaten[naam] = meet_herleidbaarheid(
            populatie,
            geredigeerde,
            achtergrondkennis,
            meetlat,
            drempel=drempel,
        )

    waarheid = {dossier.persoon_id: dossier.persoon_id for dossier in geredigeerde}
    worst_case = combineer_worst_case(
        {naam: resultaat["gokken"] for naam, resultaat in resultaten.items()},
        waarheid,
        {
            naam: resultaat["uitval"].keys()
            for naam, resultaat in resultaten.items()
        },
    )
    return bouw_aggregaat(
        resultaten,
        worst_case,
        n=n,
        seed=seed,
        achtergrondkennis=achtergrondkennis,
        drempel=drempel,
        gemeten_op=gemeten_op,
        regime=regime_van(redactor),
    )
