"""Het uitrolregister: welke wijziging wanneer live ging, en of de reeks eroverheen loopt.

Elke installatie houdt haar eigen register bij; een voorbeeld staat in
``deploys.voorbeeld.jsonl``. Zonder register blijft de markering in het rapport weg.

Twee soorten regels vragen aandacht van wie een knik in de reeks verklaart, en ze
zeggen iets verschillends:

``meting``
    De meetlat verschoof; het gemeten gedrag niet. Nieuwe dekking leest anders als
    een regressie. Twee keer voorgekomen (17-08, 20-08).
``omslag``
    De meetlat bleef gelijk; de *uitvoer van de redactor* kreeg een andere vorm.
    De aanleiding is `CLIENT`: het entiteitstype zit in de HMAC, dus dezelfde
    cliënt krijgt na die uitrol een ander token en per-type reeksen lopen niet door.

Alleen stdlib, net als de rest van de rapportageketen: ``report.py`` hoeft geen
presidio, GLiNER of Ollama te laden om een Markdown-bestand te renderen.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_DEPLOYS_PATH = Path(__file__).resolve().parent / "deploys.jsonl"
"""Het register van deze installatie; zit niet in deze repo (``.gitignore``).

Het bevat geen persoonsgegevens, maar wel wanneer er bij wie is uitgerold. Houd het
in versiebeheer bij je eigen uitrolscripts en wijs ernaar met
``SHADOWLAB_DEPLOYS_PATH``: het is de boekhouding bij de meetreeks en hoort niet per
machine uiteen te lopen.
"""

EXAMPLE_DEPLOYS_PATH = Path(__file__).resolve().parent / "deploys.voorbeeld.jsonl"
"""Verzonnen regels, één per soort; de tests controleren er het formaat mee."""

EPOCH_BEFORE = "voor"
EPOCH_AFTER = "na"
EPOCH_MIXED = "gemengd"
EPOCH_UNKNOWN = "onbekend"


def shadowlab_deploys_path() -> Path:
    raw = os.environ.get("SHADOWLAB_DEPLOYS_PATH", "")
    return Path(raw.strip()) if raw.strip() else DEFAULT_DEPLOYS_PATH


def load_deploys(path: Path | None = None) -> list[dict[str, Any]]:
    """Lees het register. Een ontbrekend bestand is leeg, geen fout.

    Onleesbare regels worden overgeslagen en niet geraden: het register wordt met
    de hand bijgehouden, en een halve regel mag de nachtrun niet stoppen. Dat het
    bestand als geheel klopt, bewaakt ``tests/shadowlab/test_deploys.py``.
    """
    target = path if path is not None else shadowlab_deploys_path()
    if not target.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def parse_ts(value: Any) -> datetime | None:
    """ISO-8601 naar een tijdzonebewuste UTC-datetime, of None.

    Een naïeve stempel wordt als UTC gelezen en niet als lokale tijd: alle
    recordtijden in dit systeem staan in UTC, en de git-tijden in het register
    staan er expliciet naar omgerekend in. Wie dat door elkaar haalt schuift de
    grens twee uur op — genoeg om records aan de verkeerde kant te laten vallen.
    """
    if not value:
        return None
    text = str(value).strip().replace(" ", "T")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def omslag_points(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Uitgerolde omslagpunten, oplopend in tijd.

    Alleen ``vps: true`` telt. Een omslagregel die nog niet op de VPS staat is een
    aankondiging, geen grens: er is nog geen record dat aan de andere kant ligt, en
    haar ``ts`` is de bouwtijd en niet het moment van omslag. De regel krijgt haar
    definitieve stempel bij de uitrol, tegelijk met ``vps: true``.
    """
    points = [
        row
        for row in rows
        if row.get("omslag") and row.get("vps") and parse_ts(row.get("ts"))
    ]
    return sorted(points, key=lambda row: parse_ts(row.get("ts")))  # type: ignore[arg-type,return-value]


def latest_omslag(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    points = omslag_points(rows)
    return points[-1] if points else None


def behaviour_deploys(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Uitrollen die het *gedrag van de redactor* raakten, oplopend in tijd.

    Waarom dit onderscheid bestaat: "de laatste uitrol" is de grens waartegen je
    beoordeelt of een productieresidual een regressie is. Alleen een uitrol die
    het redactiegedrag veranderde is daarvoor een zinnige grens. Twee soorten
    regels vallen er dus buiten:

    * ``omslag`` — verandert de vorm van de uitvoer (``PERSON`` → ``CLIENT``) en
      repareert niets. Als grens zou hij elke residual een vol bewaarvenster lang
      "pre" maken en een echte regressie na de laatste fix wegpoetsen.
    * ``gedrag: false`` — raakt alleen het meetinstrument. De canary-uitrol van
      20-08-2026 (template-set v3 + volume 25→45) is het voorbeeld: nieuwe
      sjablonen en meer injecties, geen regel anders in ``app/``.

    ``gedrag`` is expliciet en niet af te leiden uit ``meting``: de uitrol van
    17-08-2026 was *zowel* een echte fix (de initialen-herscan) als een
    meetpuntwijziging. Afwezig betekent daarom "wel" — een gewone uitrol hoeft
    niets te verklaren, een uitzondering wel.
    """
    out = [
        row
        for row in rows
        if row.get("vps")
        and not row.get("omslag")
        and row.get("gedrag", True)
        and parse_ts(row.get("ts"))
    ]
    return sorted(out, key=lambda row: parse_ts(row.get("ts")))  # type: ignore[arg-type,return-value]


def latest_behaviour_deploy(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    points = behaviour_deploys(rows)
    return points[-1] if points else None


def token_epoch(
    summary: dict[str, Any], rows: list[dict[str, Any]]
) -> str | None:
    """Aan welke kant van het jongste omslagpunt de records van deze batch liggen.

    ``None`` betekent "er is geen omslagpunt" — dan hoort er ook geen veld in de
    trendregel te staan, net zoals ``stream_backfilled`` alleen bestaat waar het
    iets zegt.

    De vergelijking gaat over ``record_window``: wanneer de *redactor* de records
    verwerkte, niet wanneer wij ze analyseerden. Voor de steekproefstroom liggen
    die dagen uit elkaar, en alleen de eerste zegt welke versie gemeten is.

    Een venster dat over de grens heen loopt levert ``gemengd``. Dat is geen
    tekortkoming van de meting: na een uitrol trekt de steekproef een vol
    bewaarvenster lang uit beide werelden, dus zo'n batch *is* er werkelijk één.
    """
    point = latest_omslag(rows)
    if point is None:
        return None
    boundary = parse_ts(point.get("ts"))
    if boundary is None:
        return None

    window = summary.get("record_window") or {}
    first = parse_ts(window.get("first"))
    last = parse_ts(window.get("last"))

    if first is not None and last is not None:
        if last <= boundary:
            return EPOCH_BEFORE
        if first >= boundary:
            return EPOCH_AFTER
        return EPOCH_MIXED

    # Geen bruikbaar venster (batches van vóór 2026-08-09 dragen het niet). Eén
    # gevolgtrekking is dan nog hard, en alleen in die richting: een record kan
    # niet later verwerkt zijn dan het moment waarop wij het analyseerden. Lag de
    # analyse vóór de grens, dan lagen alle records dat ook. Andersom bewijst het
    # niets, en dat heet dan ``onbekend`` in plaats van geraden.
    analyzed = parse_ts(summary.get("timestamp"))
    if analyzed is not None and analyzed <= boundary:
        return EPOCH_BEFORE
    return EPOCH_UNKNOWN


def omslag_note_line(point: dict[str, Any], *, with_note: bool = True) -> str:
    """De rapportregel bij een omslagpunt, zonder de epoch-uitspraak zelf.

    ``with_note`` uit voor een batch die volledig vóór de grens ligt: de
    toelichting gaat over wat er ná het omslagpunt verandert, en op zo'n rapport
    is dat een alinea die niets verklaart. Wie hem toch wil, vindt hem in het
    register.
    """
    stamp = str(point.get("ts") or "").replace("T", " ")[:16]
    mapping = point.get("token_types") or {}
    pairs = ", ".join(f"`{old}` → `{new}`" for old, new in sorted(mapping.items()))
    note = str(point.get("omslag_note") or point.get("note") or "").strip()
    line = f"Omslagpunt {stamp} UTC"
    if pairs:
        line = f"{line} ({pairs})"
    return f"{line}: {note}" if with_note and note else f"{line}."


__all__ = [
    "DEFAULT_DEPLOYS_PATH",
    "EPOCH_AFTER",
    "EPOCH_BEFORE",
    "EPOCH_MIXED",
    "EPOCH_UNKNOWN",
    "EXAMPLE_DEPLOYS_PATH",
    "behaviour_deploys",
    "latest_behaviour_deploy",
    "latest_omslag",
    "load_deploys",
    "omslag_note_line",
    "omslag_points",
    "parse_ts",
    "shadowlab_deploys_path",
    "token_epoch",
]
