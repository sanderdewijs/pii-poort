#!/usr/bin/env python3
"""Toon de beoordeelde lekken uit de reviewwachtrij, mét tekst, in de console.

Dit is het spiegelbeeld van ``decide_review_kenmerken.py``. Dat script komt er
zonder tekst uit en bewijst dat met een canary; dit script toont de tekst
juist wel, zodat de reviewer met eigen ogen kan zien waar een cijfer over gaat.
Aanleiding: PERSON-verdicts met "lek" in een venster waarin de reviewer zich
geen enkele naam herinnerde. Dan is de vraag niet wat de kenmerken zeggen,
maar wat er staat.

Draait lokaal op ``~/shadowlab``, schrijft niets weg, en toont snippets uit
echte dossiers. Draai het niet in een AI-sessie en plak de uitvoer nooit in
een issue, chat of pull request.

    .venv/bin/python scripts/shadowlab_toon_lekken.py                 # lekken binnen scope
    .venv/bin/python scripts/shadowlab_toon_lekken.py --scope alle    # ook DATE_TIME/LOCATION
    .venv/bin/python scripts/shadowlab_toon_lekken.py --verdict vals_alarm --type PERSON
    .venv/bin/python scripts/shadowlab_toon_lekken.py --request-id <id>

Per item: batch (uit de bestandsnaam), beoordeeld op, type, detectorscore,
lagen, recognizer, categorie, notitie, en de snippet met de kandidaat tussen
« en ».
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from decide_review_backtest import Item, laad_items, markeer  # noqa: E402

from shadowlab.review import REDACTED_TYPES  # noqa: E402

_BATCH_TS = re.compile(r"(\d{8})T(\d{6})Z")


def batchdatum(item: Item) -> str:
    """``findings-shadow-batch-20260823T181534Z.jsonl`` → ``2026-08-23 18:15``."""
    m = _BATCH_TS.search(item.finding_file or "")
    if not m:
        return item.batch_id or "?"
    d, t = m.group(1), m.group(2)
    return f"{d[:4]}-{d[4:6]}-{d[6:]} {t[:2]}:{t[2:4]}"


def toon(item: Item, volgnummer: int) -> None:
    print(f"\n[{volgnummer}] {batchdatum(item)}  request {item.request_id}  "
          f"span {item.start}-{item.end}")
    print(f"    type {item.type}  score {item.detector_score:.2f}  "
          f"lagen {', '.join(item.layers) or '-'}  recognizer {item.recognizer or '-'}")
    print(f"    oordeel {'lek' if item.lek else 'vals_alarm'}"
          f"{'  categorie ' + item.category if item.category else ''}"
          f"{'  fp_reason ' + item.fp_reden if item.fp_reden else ''}"
          f"{'  beoordeeld ' + item.reviewed_at[:16] if item.reviewed_at else ''}")
    if item.note:
        print(f"    notitie: {item.note}")
    print("    " + markeer(item).replace("\n", "⏎"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shadowlab", default=os.path.expanduser("~/shadowlab"))
    ap.add_argument("--verdict", choices=("lek", "vals_alarm", "alle"), default="lek")
    ap.add_argument("--scope", choices=("redactie", "alle"), default="redactie",
                    help="'redactie' (default): alleen REDACTED_TYPES")
    ap.add_argument("--type", dest="only_type", default=None, help="bijv. PERSON")
    ap.add_argument("--request-id", default=None, help="alleen dit record")
    args = ap.parse_args(argv)

    items, telling = laad_items(Path(args.shadowlab))
    keuze = []
    for it in items:
        if args.verdict == "lek" and not it.lek:
            continue
        if args.verdict == "vals_alarm" and it.lek:
            continue
        if args.scope == "redactie" and it.type not in REDACTED_TYPES:
            continue
        if args.only_type and it.type != args.only_type:
            continue
        if args.request_id and it.request_id != args.request_id:
            continue
        keuze.append(it)

    keuze.sort(key=lambda it: (it.finding_file or "", it.request_id or "", it.start))
    print(f"{telling.get('bruikbaar', 0)} verdicts met snippet; {len(keuze)} geselecteerd "
          f"(verdict={args.verdict}, scope={args.scope}"
          f"{', type=' + args.only_type if args.only_type else ''}).")
    print("Bevat dossiertekst — niet delen, niet wegschrijven.")
    for i, it in enumerate(keuze, start=1):
        toon(it, i)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
