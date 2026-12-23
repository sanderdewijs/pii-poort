"""Scoren van de meetlat tegen de bekende waarheid.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.3. Puur: geen model in de
lus. De gokken zijn hier een fixture; in productie zijn het de uitkomsten van de
modeladapter. Deze module rekent alleen, zodat de rekenkunde zonder model en
zonder echte data getoetst kan worden.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def score_reid(
    gokken: Mapping[int, int | None], waarheid: Mapping[int, int]
) -> dict[str, object]:
    """Re-id-precisie en -recall over dossiers.

    ``gokken``: dossier-id → geraden persoon-id, of ``None`` als het model
    afziet. ``waarheid``: dossier-id → de echte persoon-id.

    - recall = raak / alle dossiers: hoeveel wist het model te herleiden.
    - precisie = raak / gedane identificaties: van de keren dat het een persoon
      aanwees, hoe vaak raak. ``None`` als er geen enkele poging was (lege
      noemer), net als bij de recall-cijfers elders in shadowlab.

    Een gok voor een dossier dat niet in ``waarheid`` staat, telt niet mee: de
    waarheid bepaalt de noemer, niet wat het model toevallig teruggaf.
    """
    totaal = len(waarheid)
    pogingen = 0
    raak = 0
    for dossier_id, echte_persoon in waarheid.items():
        gok = gokken.get(dossier_id)
        if gok is None:
            continue
        pogingen += 1
        if gok == echte_persoon:
            raak += 1
    return {
        "dossiers": totaal,
        "pogingen": pogingen,
        "raak": raak,
        "precisie": (raak / pogingen) if pogingen else None,
        "recall": (raak / totaal) if totaal else None,
    }


def kalibratie(
    paren: Iterable[tuple[int, int]], drempel: int
) -> dict[str, object]:
    """Hoe goed de door het model geschatte ``k`` de echte ``k`` volgt.

    ``paren``: (geschatte_k, echte_k). We meten het op de beslissingsgrens die
    telt — "herleidbaar" = ``k <= drempel`` — want daar hangt de uitspraak van
    af, niet aan de exacte waarde. ``overeenstemming`` is het aandeel dossiers
    waar model en waarheid het eens zijn over herleidbaar-ja/nee.

    Deze maat is er voor het geval er geen grondwaarheid is (echte dossiers):
    dan leunt de meting op de modelschatting, en dit zegt hoe hard die leunt.
    """
    n = 0
    eens = 0
    geschat_herleidbaar = 0
    echt_herleidbaar = 0
    for geschatte_k, echte_k in paren:
        n += 1
        geschat = geschatte_k <= drempel
        echt = echte_k <= drempel
        if geschat:
            geschat_herleidbaar += 1
        if echt:
            echt_herleidbaar += 1
        if geschat == echt:
            eens += 1
    return {
        "n": n,
        "drempel": drempel,
        "geschat_herleidbaar": geschat_herleidbaar,
        "echt_herleidbaar": echt_herleidbaar,
        "eens": eens,
        "overeenstemming": (eens / n) if n else None,
    }
