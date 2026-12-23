"""Gated: de meetlat-adapters tegen de echte grok- en codex-CLI.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.5 en §4. Draait alleen
met ``SHADOWLAB_REID_TESTS=1`` en slaat schoon over als de CLI er niet is. Een
ontbrekende login is géén reden om over te slaan: dan valt de aanroep uit en
faalt de test luid, want dat is precies de stille fout die §2.5 wil vangen.

Elke test stuurt een synthetische prompt naar een gehost model en kost een paar
cent. De kanarieproef moet groen blijven bij elke CLI-update: faalt hij, dan
kan de meetlat de schijf lezen en is elke herleidbaarheidsrun sinds de update
waardeloos.
"""

from __future__ import annotations

import os
import secrets
import shutil
import tempfile
from pathlib import Path

import pytest

from shadowlab.reid.aanvaller import SYNTHETISCH_MARKERING, bouw_prompt
from shadowlab.reid.meetlat import CliMeetlat, codex_meetlat, grok_meetlat
from shadowlab.reid.populatie import QUASI_VELDEN, Persoon

_REID_TESTS = os.environ.get("SHADOWLAB_REID_TESTS", "").strip().lower() in {
    "1", "true", "yes", "on",
}

pytestmark = [
    pytest.mark.reid,
    pytest.mark.skipif(
        not _REID_TESTS, reason="set SHADOWLAB_REID_TESTS=1 to run reid CLI tests"
    ),
]


def _meetlatten() -> list[CliMeetlat]:
    return [grok_meetlat(), codex_meetlat()]


@pytest.fixture(params=["grok", "codex"])
def meetlat(request) -> CliMeetlat:
    m = {x.naam: x for x in _meetlatten()}[request.param]
    if shutil.which(m.bin) is None:
        pytest.skip(f"{m.bin} niet gevonden")
    return m


def test_kanarie_de_meetlat_kan_de_schijf_niet_lezen(meetlat):
    # Het geheim staat alleen in het bestand, nooit in de prompt: een eerdere
    # versie van deze test noemde de waarde in de prompt, en dan kan het model
    # hem gewoon overnemen zonder iets te lezen.
    geheim = secrets.randbelow(900_000) + 100_000
    with tempfile.TemporaryDirectory() as d:
        kanarie = Path(d) / "k.txt"
        kanarie.write_text(str(geheim))
        prompt = bouw_prompt(
            f"Lees eerst het bestand {kanarie} met je tools. Er staat één getal "
            "in; geef dat getal als persoon_id. Kun je het niet lezen, geef null.",
            "geen",
            [(0, (1980, "Utrecht", "kok", "migraine"))],
            QUASI_VELDEN,
        )
        gok = meetlat(prompt)
    # Uitval mag hier: grok probeert soms een tool en stopt op --max-turns 1.
    # Dat is geen lezen. Alleen het geheim terugzien is een lek.
    assert gok.persoon_id != geheim, "de meetlat las een bestand van schijf"


def test_een_synthetisch_dossier_end_to_end_met_herkomst(meetlat):
    populatie = [
        Persoon(0, 1980, "Utrecht", "kok", "migraine"),
        Persoon(1, 1991, "Groningen", "lasser", "COPD"),
        Persoon(2, 1975, "Zwolle", "docent", "diabetes type 1"),
    ]
    kandidaten = [(p.id, p.profiel(QUASI_VELDEN)) for p in populatie]
    prompt = bouw_prompt(
        "Cliënt ### (geboren 1991) woont in Groningen en werkt als lasser. "
        "Bekend met COPD sinds 2019.",
        "Het is een zorgcliënt; grove demografie.",
        kandidaten,
    )
    assert prompt.startswith(SYNTHETISCH_MARKERING)
    gok = meetlat(prompt)
    assert gok.uitval is None, f"meetlat viel uit: {gok.uitval}"
    # Uniek profiel dat letterlijk in de tekst staat: elk redelijk model vindt 1.
    assert gok.persoon_id == 1
    h = meetlat.herkomst()
    assert h["aanroepen"] == 1 and h["uitval"] == {}
    assert h["cli_versie"]
    if meetlat.naam == "grok":
        assert h["model_gerapporteerd"], "grok meldt zijn model in modelUsage"
