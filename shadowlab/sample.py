"""Gestratificeerde steekproef uit het shadow-log, naast de lopende export.

Waarom naast en niet in ``ShadowExporter``
------------------------------------------
De exporteur is incrementeel: een cursor schuift door de tijd en levert
"alles sinds de vorige run". Dat is precies goed voor een canary-stroom, die
elke nacht vers wordt aangemaakt. Voor productiedata wil je iets anders: een
greep die elke nacht andere records aan de beurt laat komen, gespreid over het
venster dat er nog is. Een cursor kan dat niet uitdrukken — die loopt één kant
op en is na één passage leeg.

Vandaar een tweede mechanisme met een eigen boekhouding: geen cursor maar een
grootboek (``sampled.json``) van al getrokken request_id's. Wat erin staat komt
niet nog eens aan de beurt, dus nachtelijke runs roteren vanzelf door de
voorraad in plaats van steeds dezelfde records te herkauwen.

Waarom per dag en niet per maand
--------------------------------
Dit stratificeerde eerst per kalendermaand, met ``--since 2026-01-01`` als
ondergrens. In productie kon dat niet werken: ``SHADOW_RETENTION_DAYS=14``
snoeit het shadow-log elke nacht, dus er stond nooit meer dan één maandbucket
in. "Maximaal N per maand" was daarmee in de praktijk "N per nacht", een vast
getal dat niet meeschaalde met het venster — bij een instroom van ~18
records/dag en N=8 verliep meer dan de helft ongezien.

Per dag klopt de rekensom wel. Het venster telt net zoveel buckets als er
bewaardagen zijn, dus de nachtelijke capaciteit is ``per_day × bewaardagen``.
Staat die boven de dagelijkse instroom, dan is elke dagbucket leeggetrokken
voordat hij verloopt en zakt de trekking daarna vanzelf terug naar de
instroom. Blijft hij eronder, dan is dat nu zichtbaar in :class:`Coverage` in
plaats van stil.

Dataminimalisatie
-----------------
De trekking gebeurt op ``(request_id, dag)`` zónder decryptie; pas de gekozen
rijen worden ontsleuteld. Een steekproef van veertig records leest dus niet een
venster aan cliënttekst in het procesgeheugen.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from app.vault import Vault
from shadowlab.export import filter_stream_slug, unique_batch_path

LEDGER_FILENAME = "sampled.json"


@dataclass(frozen=True)
class Coverage:
    """Hoeveel van het venster deze stroom werkelijk te zien krijgt.

    Zonder deze telling is een te krappe trekking onzichtbaar: de run meldt
    keurig hoeveel records hij pakte, en zwijgt over de rest die op de
    bewaartermijn verloopt zonder ooit door een detectielaag te zijn gegaan.
    """

    candidates: int
    """Rijen in het venster na de filters, ongeacht het grootboek."""

    already_drawn: int
    """Daarvan al eerder getrokken."""

    drawn_now: int

    backlog: int
    """Nog nooit getrokken, ook vanavond niet."""

    expiring_unseen: int
    """Backlog die bij dit tempo de bewaargrens niet haalt. 0 als de bewaartermijn onbekend is."""


@dataclass(frozen=True)
class Draw:
    """Een trekking zoals hij eruit zou zien, plus wat hij niet dekt."""

    per_day: dict[str, list[str]]
    coverage: Coverage

    @property
    def total(self) -> int:
        return sum(len(ids) for ids in self.per_day.values())


@dataclass(frozen=True)
class SampleResult:
    path: Path | None
    exported: int
    undecryptable: int
    per_day: dict[str, int]
    coverage: Coverage
    exhausted: bool
    """True als er niets meer te trekken viel — alles is een keer aan de beurt geweest."""


class ShadowSampler:
    """Trek per dag een aselecte steekproef en schrijf één JSONL-batch.

    Schrijft naar ``export_dir/sample-<slug>/`` met een eigen grootboek, zodat
    de stroom niet botst met de cursor-gestuurde exportstromen en rsync hem als
    losse submap kan behandelen.
    """

    def __init__(
        self,
        vault: Vault,
        export_dir: Path,
        *,
        per_day: int = 3,
        since: str | None = None,
        until: str | None = None,
        vault_id: str | None = None,
        source: str | None = None,
        seed: int | None = None,
        retention_days: int = 0,
        now: datetime | None = None,
    ) -> None:
        self._vault = vault
        self._per_day = per_day
        self._since = since
        self._until = until
        self._vault_id = vault_id
        self._source = source
        self._seed = seed
        self._retention_days = retention_days
        self._now = now
        self._export_dir = export_dir / sample_stream_slug(vault_id, source)

    @property
    def export_dir(self) -> Path:
        """Map met het grootboek en de batchbestanden van deze stroom."""
        return self._export_dir

    @property
    def _ledger_path(self) -> Path:
        return self._export_dir / LEDGER_FILENAME

    def _load_ledger(self) -> set[str]:
        if not self._ledger_path.exists():
            return set()
        ledger = json.loads(self._ledger_path.read_text(encoding="utf-8"))
        return set(ledger["request_ids"])

    def _save_ledger(self, request_ids: set[str]) -> None:
        self._ledger_path.write_text(
            json.dumps({"request_ids": sorted(request_ids)}),
            encoding="utf-8",
        )

    def _expiring_unseen(self, undrawn_per_day: dict[str, int]) -> int:
        """Backlog die verloopt voordat hij aan de beurt komt.

        Een record van dag D staat er nog ``retention_days - ouderdom`` nachten;
        de run van vanavond is daar één van en is al geweest. Wat de resterende
        nachten à ``per_day`` niet opnemen, haalt de bewaargrens niet. Het is een
        schatting op het huidige tempo, geen voorspelling — meer instroom
        verandert er niets aan, want elke dag heeft zijn eigen bucket.
        """
        if self._retention_days <= 0:
            return 0

        today = (self._now or datetime.now(UTC)).date()
        at_risk = 0
        for day, remaining in undrawn_per_day.items():
            try:
                age = (today - date.fromisoformat(day)).days
            except ValueError:
                continue
            nights_left = max(0, self._retention_days - age - 1)
            at_risk += max(0, remaining - self._per_day * nights_left)
        return at_risk

    def select(self) -> Draw:
        """De trekking plus haar dekking, zonder iets te ontsleutelen.

        Losgetrokken van :meth:`run` zodat een aanroeper — en de tests — de
        trekking kan inspecteren zonder cliënttekst aan te raken.
        """
        candidates = self._vault.fetch_shadow_candidates(
            since=self._since,
            until=self._until,
            vault_id=self._vault_id,
            source=self._source,
        )
        seen = self._load_ledger()

        by_day: dict[str, list[str]] = defaultdict(list)
        already_drawn = 0
        for request_id, day in candidates:
            if request_id in seen:
                already_drawn += 1
            else:
                by_day[day].append(request_id)

        rng = random.Random(self._seed)
        chosen: dict[str, list[str]] = {}
        undrawn: dict[str, int] = {}
        for day in sorted(by_day):
            pool = by_day[day]
            # random.sample() faalt zodra k > len(pool); een magere dag levert
            # simpelweg alles wat hij nog heeft.
            picked = sorted(rng.sample(pool, min(self._per_day, len(pool))))
            chosen[day] = picked
            undrawn[day] = len(pool) - len(picked)

        drawn_now = sum(len(ids) for ids in chosen.values())
        coverage = Coverage(
            candidates=len(candidates),
            already_drawn=already_drawn,
            drawn_now=drawn_now,
            backlog=sum(undrawn.values()),
            expiring_unseen=self._expiring_unseen(undrawn),
        )
        return Draw(per_day=chosen, coverage=coverage)

    def run(self) -> SampleResult:
        """Trek, ontsleutel alleen de trekking, en schrijf één batch.

        Net als bij de exporteur wordt eerst naar ``.part`` geschreven en pas
        bij een complete batch hernoemd, zodat rsync nooit een half bestand ziet.
        """
        self._export_dir.mkdir(parents=True, exist_ok=True)
        draw = self.select()
        request_ids = [rid for ids in draw.per_day.values() for rid in ids]

        if not request_ids:
            return SampleResult(
                path=None,
                exported=0,
                undecryptable=0,
                per_day={},
                coverage=draw.coverage,
                exhausted=True,
            )

        entries = self._vault.fetch_shadow_by_request_ids(request_ids)

        batch_path = unique_batch_path(self._export_dir, datetime.now(UTC))
        part_path = batch_path.with_suffix(".jsonl.part")

        exported = 0
        undecryptable = 0
        with part_path.open("w", encoding="utf-8") as fh:
            for entry in entries:
                if entry["redacted_text"] is None:
                    undecryptable += 1
                    continue
                fh.write(
                    json.dumps(
                        {
                            "request_id": entry["request_id"],
                            "vault_id": entry["vault_id"],
                            "source": entry["source"],
                            "timestamp": entry["timestamp"],
                            "spans": json.loads(str(entry["span_metadata"])),
                            "redacted_text": entry["redacted_text"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                exported += 1

        if exported:
            part_path.rename(batch_path)
        else:
            part_path.unlink()

        # Het grootboek krijgt élk getrokken id, ook de onontsleutelbare: die
        # blijven kapot, en opnieuw trekken zou de steekproef elke nacht een
        # stukje kleiner maken.
        self._save_ledger(self._load_ledger() | set(request_ids))

        return SampleResult(
            path=batch_path if exported else None,
            exported=exported,
            undecryptable=undecryptable,
            per_day={day: len(ids) for day, ids in draw.per_day.items() if ids},
            coverage=draw.coverage,
            exhausted=False,
        )


def sample_stream_slug(vault_id: str | None, source: str | None) -> str:
    """Submap voor deze steekproefstroom, altijd met ``sample-``-voorvoegsel.

    Het voorvoegsel houdt de steekproef herkenbaar los van de cursor-stromen
    van ``ShadowExporter``, ook als de filters toevallig gelijk zijn.
    """
    slug = filter_stream_slug(vault_id, source)
    return f"sample-{slug}" if slug is not None else "sample-all"
