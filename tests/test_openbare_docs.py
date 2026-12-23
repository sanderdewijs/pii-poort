"""Bewaakt wat een buitenstaander als eerste leest en uitvoert.

Vier afspraken die machinaal te controleren zijn: de twee README's laten dezelfde
commando's en cijfers zien, elke lokale link bestaat, elk voorbeeld-BSN
komt uit de testreeks, en elke instelling die de
service leest is via compose ook echt in te stellen. Aanleiding voor de laatste:
de GLiNER-variabelen stonden in ``.env.example`` maar bereikten de container
nooit, zodat ``/v1/verify`` in Docker altijd 503 gaf.

Of de tekst klopt blijft mensenwerk.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.recognizers.nl_bsn import passes_elfproef

ROOT = Path(__file__).resolve().parent.parent
MARKDOWN = sorted([*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md")])
LINK = re.compile(r"\]\(([^)\s]+)\)")
ENV_IN_CODE = re.compile(r'"((?:PII|REDACT|SHADOW|VAULT|LOG)_[A-Z_]+)"')


def _lees(naam: str) -> str:
    return (ROOT / naam).read_text(encoding="utf-8")


def _bash(tekst: str) -> list[str]:
    """Bashblokken zonder commentaarregels; die zijn vertaald."""
    return [
        "\n".join(r for r in blok.splitlines() if not r.startswith("#"))
        for blok in re.findall(r"```bash\n(.*?)```", tekst, re.DOTALL)
    ]


def test_readmes_hebben_dezelfde_commandos_en_cijfers() -> None:
    en, nl = _lees("README.md"), _lees("README.nl.md")
    assert _bash(en), "geen commando's gevonden in README.md"
    assert _bash(en) == _bash(nl)
    cijfers = re.compile(r"\|\s*(\d+)\s*\|\s*(\d+)\s*\|")
    assert cijfers.findall(en) == cijfers.findall(nl) != []


def test_cijfertabel_telt_op_tot_de_tekst() -> None:
    en = _lees("README.md")
    rijen = [(int(a), int(b)) for a, b in re.findall(r"\|\s*(\d+)\s*\|\s*(\d+)\s*\|", en)]
    totaal, schoon = sum(a for a, _ in rijen), sum(b for _, b in rijen)
    assert f"{totaal} invented values, {schoon} came out" in en
    assert f"{schoon / totaal:.1%}" in en


def _ankers(pad: Path) -> set[str]:
    koppen = re.findall(r"^#+ (.+)$", pad.read_text(encoding="utf-8"), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", k.lower()).strip().replace(" ", "-") for k in koppen}


@pytest.mark.parametrize("pad", MARKDOWN, ids=lambda p: str(p.relative_to(ROOT)))
def test_lokale_links_bestaan(pad: Path) -> None:
    for doel in LINK.findall(pad.read_text(encoding="utf-8")):
        if "://" in doel or doel.startswith("mailto:"):
            continue
        bestand, _, anker = doel.partition("#")
        gericht = (pad.parent / bestand).resolve() if bestand else pad
        assert gericht.exists(), f"{pad.name}: {doel} bestaat niet"
        if anker and gericht.suffix == ".md":
            assert anker in _ankers(gericht), f"{pad.name}: kop {doel} bestaat niet"


def test_elke_instelling_van_de_service_komt_in_de_container() -> None:
    gelezen = {
        naam for p in (ROOT / "app").rglob("*.py")
        for naam in ENV_IN_CODE.findall(p.read_text(encoding="utf-8"))
    }
    compose = set(re.findall(r"^\s+- ([A-Z_]+)=", _lees("docker-compose.yml"), re.MULTILINE))
    voorbeeld = set(re.findall(r"^([A-Z_]+)=", _lees(".env.example"), re.MULTILINE))
    assert "PII_TOKEN" in gelezen
    assert gelezen - compose == set(), "niet doorgegeven in docker-compose.yml"
    assert gelezen - voorbeeld == set(), "niet beschreven in .env.example"


def test_voorbeeld_bsn_komt_uit_de_testreeks() -> None:
    """Een nummer dat de elfproef doorstaat kan van een echt persoon zijn.

    Alleen 99997xxxx t/m 99999xxxx wordt nooit uitgegeven; dezelfde reeks als in
    ``shadowlab/canary/values.py``. Geldt voor de hele repo, ook voor tests.
    """
    fout = []
    for pad in ROOT.rglob("*"):
        rel = pad.relative_to(ROOT)
        if (
            not pad.is_file()
            or pad.suffix not in {".md", ".py", ".sh", ".txt", ".jsonl", ".yml", ".toml", ".html"}
            or rel.parts[0] in {".git", ".idea", ".venv", "venv", "data"}
        ):
            continue
        for treffer in re.finditer(
            r"(?<!\d)\d{3}([ .-]?)\d{3}\1\d{3}(?!\d)", pad.read_text(encoding="utf-8")
        ):
            cijfers = re.sub(r"\D", "", treffer.group())
            if passes_elfproef(cijfers) and not re.match(r"9999[789]", cijfers):
                fout.append(f"{rel}: {cijfers}")
    assert not fout, fout
