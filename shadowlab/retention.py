"""Bewaartermijn op meetmateriaal, op basis van de batchdatum in de bestandsnaam.

Waarom niet op wijzigingstijd
-----------------------------
De opruiming stond eerst in een shellscript als ``find -mtime +N -delete``.
Dat werkte niet: de rapportstap herschrijft élke run alle rapporten, ook de
ongewijzigde, waardoor hun mtime elke nacht opnieuw op vandaag komt te staan.
Rapporten werden in de ogen van ``find`` dus nooit ouder dan een dag en zijn
nooit verlopen — precies de bestanden die snippets van gelekte fragmenten
bevatten. Findings hielden hun echte mtime en verliepen wél, zodat de
bewaartermijn stilletjes half werkte.

De batchdatum staat in de naam (``…-shadow-batch-20260806T141238Z…``) en die
verandert niet als het bestand opnieuw geschreven wordt. Dat is de leeftijd
die je bedoelt: hoe oud is het gemeten materiaal, niet wanneer raakte een
script het bestand voor het laatst aan.

Wat blijft
----------
``trend.jsonl`` bevat alleen geaggregeerde cijfers, geen snippets, en valt
daarom buiten de bewaartermijn. Het review-grootboek (``SHADOWLAB_REVIEW_DIR``)
hoort hier niet eens te worden aangeboden: het bevat geen dossiertekst en
is bewust permanent. Bestanden waaruit geen batchdatum te lezen is worden met
rust gelaten en geteld: iets ongevraagd wissen is hier erger dan iets te lang
bewaren.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

BATCH_STAMP_RE = re.compile(r"shadow-batch-(\d{8}T\d{6}Z)")

PRUNABLE_PATTERNS = ("findings-*.jsonl", "summary-*.json", "report-*.md")
"""Bevatten snippets of per-record detail.

``trend.jsonl`` staat er bewust niet bij, en het review-grootboek al helemaal
niet: dat bevat geen dossiertekst en is permanent.
"""


@dataclass
class PruneResult:
    deleted: dict[str, int] = field(default_factory=dict)
    unparsed: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.deleted.values())


def batch_timestamp(name: str) -> datetime | None:
    """Lees de batchdatum uit een bestandsnaam, of geef None.

    Verdraagt het volgnummer dat ``unique_batch_path`` toevoegt bij twee runs
    binnen dezelfde seconde (``…Z-2.jsonl``): de regex ankert op de stempel
    zelf en negeert wat erachter komt.
    """
    match = BATCH_STAMP_RE.search(name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def prune(
    directories: list[Path],
    retention_days: int,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
) -> PruneResult:
    """Wis meetmateriaal ouder dan ``retention_days``, geteld per soort.

    ``retention_days <= 0`` betekent "nooit opruimen", gelijk aan
    ``VAULT_RETENTION_DAYS``/``SHADOW_RETENTION_DAYS`` in ``.env.example``.
    """
    result = PruneResult()
    if retention_days <= 0:
        return result

    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(days=retention_days)

    for directory in directories:
        if not directory.is_dir():
            continue
        for pattern in PRUNABLE_PATTERNS:
            for path in sorted(directory.glob(pattern)):
                stamp = batch_timestamp(path.name)
                if stamp is None:
                    result.unparsed.append(path.name)
                    continue
                if stamp >= cutoff:
                    continue
                kind = path.name.split("-", 1)[0]
                result.deleted[kind] = result.deleted.get(kind, 0) + 1
                if not dry_run:
                    path.unlink()

    return result
