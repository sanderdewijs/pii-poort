"""Bewaakt dat het ontwerpdocument de CLI beschrijft die er werkelijk is.

Aanleiding: `docs/shadowlab-ontwerp.md` noemde vier subcommando's terwijl het er
zes waren. Dat leek onschuldig — een document loopt nu eenmaal achter — tot het
uitrolplan voor de VPS erop gebaseerd werd. Dat plan ging daardoor uit van een
cursor-export voor de productiestroom en van vlaggen die de CLI niet meer kent,
en zou 's nachts stil canary's zonder productierecords hebben gepubliceerd.

Een architectuurdocument dat niemand afdwingt, drift. Deze test dwingt precies
het stukje af dat machinaal te controleren is: de lijst subcommando's. Dat het
diagram klopt blijft mensenwerk, maar wie hier een commando toevoegt komt in
ieder geval langs het document.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ONTWERP = REPO_ROOT / "docs" / "shadowlab-ontwerp.md"

DOC_ROW = re.compile(r"^\|\s*`shadowlab ([a-z-]+)`\s*\|", re.MULTILINE)
"""Regels uit de subcommandotabel: | `shadowlab canary` | VPS | … |"""


def documented_subcommands() -> set[str]:
    return set(DOC_ROW.findall(ONTWERP.read_text(encoding="utf-8")))


def actual_subcommands() -> set[str]:
    """Uit ``--help``, niet uit de parser-interne structuur.

    Het gaat om wat een gebruiker op de VPS te zien krijgt als hij het commando
    verkeerd typt; dat is de bron waar het document mee moet kloppen.
    """
    help_text = subprocess.run(
        [sys.executable, "-m", "shadowlab", "--help"],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO_ROOT,
    ).stdout

    # argparse breekt de keuzelijst over meerdere regels zodra hij te lang wordt.
    match = re.search(r"\{([a-z,\s-]+)\}", " ".join(help_text.split()))
    assert match is not None, help_text
    return {choice.strip() for choice in match.group(1).split(",") if choice.strip()}


def test_design_doc_lists_every_subcommand() -> None:
    documented = documented_subcommands()
    actual = actual_subcommands()

    assert documented, "geen subcommandotabel gevonden in docs/shadowlab-ontwerp.md"
    assert documented == actual, (
        f"docs/shadowlab-ontwerp.md loopt uit de pas met de CLI. "
        f"Niet gedocumenteerd: {sorted(actual - documented) or '-'}. "
        f"Beschreven maar verdwenen: {sorted(documented - actual) or '-'}."
    )
