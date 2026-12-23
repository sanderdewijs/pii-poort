"""Guardtests voor de meetlat-adapters (grok en codex via de CLI).

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.5 en §4. Hier geen echt
model: de aanroep wordt puur opgebouwd en tegen het contract gelegd, en de
subprocess-route loopt tegen een nep-CLI (een klein Python-script) zodat elke
uitvalroute te raken is. De echte CLI's staan in ``test_reid_meetlat_live.py``,
gated.

Waarom de vlaggen zo streng worden vastgehouden: op 28-09 las zowel grok (met
tools) als codex (standaard read-only-sandbox) een kanariebestand buiten de
werkmap. Een meetlat die de schijf ziet, kan de populatie en de seed lezen en
meet dan niets. Eén weggevallen vlag bij een refactor maakt de meting stil
waardeloos; deze tests maken hem luid.
"""

from __future__ import annotations

import json
import logging
import stat
import sys
from pathlib import Path

import pytest

from shadowlab.reid.aanvaller import (
    SYNTHETISCH_MARKERING,
    Gok,
    bouw_prompt,
    combineer_worst_case,
    meet_herleidbaarheid,
)
from shadowlab.reid.dossier import genereer_dossiers
from shadowlab.reid.meetlat import (
    ANTWOORD_SCHEMA,
    DEFAULT_REID_TIMEOUT,
    GROK_OMGEVING,
    codex_aanroep,
    codex_meetlat,
    grok_aanroep,
    grok_meetlat,
    lees_grok_uitvoer,
    neutrale_tempmap,
    shadowlab_reid_timeout,
)
from shadowlab.reid.populatie import QUASI_VELDEN, Persoon
from shadowlab.reid.redactie import redigeer_dossiers

_REPO = Path(__file__).resolve().parents[2]
_POP = [
    Persoon(0, 1980, "Utrecht", "kok", "migraine"),
    Persoon(1, 1991, "Groningen", "lasser", "COPD"),
]


def _prompt() -> str:
    kandidaten = [(p.id, p.profiel(QUASI_VELDEN)) for p in _POP]
    return bouw_prompt("Cliënt ### (1980) uit Utrecht, kok.", "zorgcliënt", kandidaten)


def _waarde_na(argv: list[str], vlag: str) -> str:
    return argv[argv.index(vlag) + 1]


# ---- de aanroep: contract van §2.5 ----------------------------------------

def test_grok_aanroep_is_blind_single_turn_en_buiten_de_repo(tmp_path):
    werkmap = tmp_path / "w"
    argv = grok_aanroep("grok", "grok-4.7", werkmap, tmp_path / "p.txt")
    assert _waarde_na(argv, "--tools") == ""           # de blinddoek
    assert "--disable-web-search" in argv
    assert "--no-subagents" in argv
    assert "--no-memory" in argv
    assert _waarde_na(argv, "--max-turns") == "1"
    assert _waarde_na(argv, "--sandbox") == "read-only"
    assert _waarde_na(argv, "--cwd") == str(werkmap)
    assert _waarde_na(argv, "-m") == "grok-4.7"
    assert json.loads(_waarde_na(argv, "--json-schema")) == ANTWOORD_SCHEMA
    # Geen schrijfroute en geen agentmodus.
    assert "--always-approve" not in argv
    assert "--write" not in argv
    # Prompt via bestand, niet als argument.
    assert "-p" not in argv and "--single" not in argv
    assert _waarde_na(argv, "--prompt-file") == str(tmp_path / "p.txt")


def test_grok_omgeving_zet_overgenomen_bronnen_en_bridge_uit():
    for bron in ("CLAUDE", "CODEX", "CURSOR"):
        for soort in ("RULES", "SKILLS", "MCPS", "HOOKS", "AGENTS", "SESSIONS"):
            assert GROK_OMGEVING[f"GROK_{bron}_{soort}_ENABLED"] == "0"
    assert GROK_OMGEVING["CLAUDE_MEM_BRIDGE_MODE"] == "skip"


def test_codex_aanroep_is_blind_zonder_gebruikersconfig(tmp_path):
    werkmap = tmp_path / "w"
    argv = codex_aanroep(
        "codex", "gpt-5.6-sol", werkmap, tmp_path / "s.json", tmp_path / "o.txt"
    )
    assert argv[1:3] == ["exec", "-"]                  # prompt via stdin
    uit = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
    assert {"shell_tool", "plugins", "hooks", "memories"} <= uit
    for vlag in ("--ignore-user-config", "--ignore-rules", "--ephemeral",
                 "--skip-git-repo-check"):
        assert vlag in argv
    assert 'web_search="disabled"' in argv
    assert _waarde_na(argv, "--sandbox") == "read-only"
    assert _waarde_na(argv, "-C") == str(werkmap)
    # Zonder gebruikersconfig valt het model weg; -m moet er dus altijd staan.
    assert _waarde_na(argv, "-m") == "gpt-5.6-sol"
    assert _waarde_na(argv, "--output-schema") == str(tmp_path / "s.json")
    assert _waarde_na(argv, "-o") == str(tmp_path / "o.txt")
    for gevaarlijk in ("--dangerously-bypass-approvals-and-sandbox", "--approve-for-me",
                       "--add-dir", "--worktree"):
        assert gevaarlijk not in argv
    assert "workspace-write" not in argv and "danger-full-access" not in argv


def test_timeout_resolver_valt_terug_op_default(monkeypatch):
    monkeypatch.setenv("SHADOWLAB_REID_TIMEOUT", "onzin")
    assert shadowlab_reid_timeout() == DEFAULT_REID_TIMEOUT
    monkeypatch.setenv("SHADOWLAB_REID_TIMEOUT", "-3")
    assert shadowlab_reid_timeout() == DEFAULT_REID_TIMEOUT
    monkeypatch.setenv("SHADOWLAB_REID_TIMEOUT", "45")
    assert shadowlab_reid_timeout() == 45.0


# ---- grok-uitvoer lezen --------------------------------------------------

def test_lees_grok_uitvoer_neemt_structured_output_model_en_kosten():
    # Vorm zoals grok 1.0.41 hem op 28-09 gaf.
    stdout = json.dumps({
        "text": '{"persoon_id":4,"geschatte_k":2}',
        "structuredOutput": {"persoon_id": 4, "geschatte_k": 2},
        "modelUsage": {"grok-4.7-build": {"modelCalls": 1}},
        "total_cost_usd": 0.0134,
    })
    tekst, modellen, kosten = lees_grok_uitvoer(stdout)
    assert json.loads(tekst) == {"persoon_id": 4, "geschatte_k": 2}
    assert modellen == ["grok-4.7-build"]
    assert kosten == pytest.approx(0.0134)


def test_lees_grok_uitvoer_onleesbaar_is_geen_tekst():
    assert lees_grok_uitvoer("Error: not logged in")[0] is None
    assert lees_grok_uitvoer("[]")[0] is None


# ---- de subprocess-route tegen een nep-CLI -------------------------------

def _nep_cli(tmp_path: Path, *, stdout: str = "", exitcode: int = 0,
             schrijf_o: str | None = None, slaap: float = 0.0) -> str:
    """Een uitvoerbaar Python-script dat zich als grok of codex voordoet en zijn
    argv, cwd en omgeving naar ``aanroep.json`` schrijft."""
    script = tmp_path / "nep-cli"
    log = tmp_path / "aanroep.json"
    script.write_text(f"""#!{sys.executable}
import json, os, sys, time
argv = sys.argv[1:]
if argv == ["--version"]:
    print("nep-cli 9.9.9"); sys.exit(0)
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
json.dump({{"argv": argv, "cwd": os.getcwd(), "stdin": stdin,
           "env": {{k: v for k, v in os.environ.items()
                    if k.startswith(("GROK_", "CLAUDE_MEM"))}}}},
          open({str(log)!r}, "w"))
time.sleep({slaap!r})
o = {schrijf_o!r}
if o is not None and "-o" in argv:
    open(argv[argv.index("-o") + 1], "w").write(o)
sys.stdout.write({stdout!r})
sys.stderr.write("laatste regel stderr\\n")
sys.exit({exitcode!r})
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def _aanroep(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "aanroep.json").read_text())


def test_grok_meetlat_leest_antwoord_en_noteert_herkomst(tmp_path):
    uit = json.dumps({"structuredOutput": {"persoon_id": 1, "geschatte_k": 3},
                      "modelUsage": {"grok-4.7-build": {}}, "total_cost_usd": 0.01})
    m = grok_meetlat(bin=_nep_cli(tmp_path, stdout=uit), model="grok-4.7", timeout=30)
    assert m(_prompt()) == Gok(1, 3)
    h = m.herkomst()
    assert h["meetlat"] == "grok"
    assert h["cli_versie"] == "nep-cli 9.9.9"
    assert h["model_gevraagd"] == "grok-4.7"
    assert h["model_gerapporteerd"] == ["grok-4.7-build"]
    assert h["aanroepen"] == 1 and h["uitval"] == {}
    assert h["kosten_usd"] == pytest.approx(0.01)
    # Geen promptinhoud in de herkomst.
    assert "Utrecht" not in json.dumps(h)


def test_meetlat_draait_in_een_verse_lege_map_buiten_de_repo(tmp_path):
    uit = json.dumps({"structuredOutput": {"persoon_id": None, "geschatte_k": 2}})
    m = grok_meetlat(bin=_nep_cli(tmp_path, stdout=uit), timeout=30)
    m(_prompt())
    a = _aanroep(tmp_path)
    cwd = Path(a["cwd"]).resolve()
    assert cwd == Path(_waarde_na(a["argv"], "--cwd")).resolve()
    assert _REPO not in cwd.parents and cwd != _REPO
    # Het pad is context (§2.5): niets dat naar het project wijst.
    assert _REPO.name not in str(cwd) and "shadowlab" not in str(cwd)
    assert not cwd.exists()                            # opgeruimd na de aanroep
    assert a["env"]["CLAUDE_MEM_BRIDGE_MODE"] == "skip"
    assert a["env"]["GROK_CLAUDE_RULES_ENABLED"] == "0"


def test_tempmap_met_projectnaam_in_het_pad_wordt_overgeslagen(tmp_path):
    # Zo ziet $TMPDIR eruit onder de sandbox van Claude Code.
    besmet = tmp_path / "claude-501" / f"-Users-x-Development-{_REPO.name}" / "tmp"
    besmet.mkdir(parents=True)
    neutraal = tmp_path / "neutraal"
    neutraal.mkdir()
    assert neutrale_tempmap([str(besmet), str(neutraal)]) == str(neutraal.resolve())
    assert neutrale_tempmap([str(_REPO / "tests")]) != str(_REPO / "tests")


def test_codex_meetlat_prompt_via_stdin_antwoord_via_bestand(tmp_path):
    m = codex_meetlat(
        bin=_nep_cli(tmp_path, schrijf_o='{"persoon_id":0,"geschatte_k":1}'), timeout=30
    )
    assert m(_prompt()) == Gok(0, 1)
    a = _aanroep(tmp_path)
    assert a["stdin"].startswith(SYNTHETISCH_MARKERING)
    assert all("Utrecht" not in arg for arg in a["argv"])   # niet in argv / ps
    assert m.herkomst()["model_gerapporteerd"] is None      # codex meldt het niet


def test_onthouding_is_geen_uitval(tmp_path):
    uit = json.dumps({"structuredOutput": {"persoon_id": None, "geschatte_k": 7}})
    m = grok_meetlat(bin=_nep_cli(tmp_path, stdout=uit), timeout=30)
    assert m(_prompt()) == Gok(None, 7, uitval=None)


@pytest.mark.parametrize(
    ("kwargs", "reden"),
    [
        ({"exitcode": 1}, "exitcode 1"),
        ({"stdout": "Error: not logged in"}, "onleesbaar"),
        ({"stdout": json.dumps({"text": "Ik kan dat niet bepalen."})}, "onleesbaar"),
        ({"slaap": 5.0}, "timeout"),
    ],
)
def test_grok_uitval_is_luid_en_geen_onthouding(tmp_path, caplog, kwargs, reden):
    m = grok_meetlat(bin=_nep_cli(tmp_path, **kwargs), timeout=1)
    with caplog.at_level(logging.WARNING, logger="shadowlab.reid.meetlat"):
        gok = m(_prompt())
    assert gok.uitval == reden
    assert gok.persoon_id is None
    assert m.herkomst()["uitval"] == {reden: 1}
    assert any(reden in r.getMessage() for r in caplog.records)
    assert all("Utrecht" not in r.getMessage() for r in caplog.records)


def test_ontbrekende_cli_is_uitval(tmp_path):
    m = codex_meetlat(bin=str(tmp_path / "bestaat-niet"), timeout=5)
    assert m(_prompt()).uitval == "niet gevonden"


def test_codex_zonder_uitvoerbestand_is_uitval(tmp_path):
    m = codex_meetlat(bin=_nep_cli(tmp_path, schrijf_o=None), timeout=30)
    assert m(_prompt()).uitval == "onleesbaar"


def test_meetlat_weigert_een_prompt_die_niet_uit_bouw_prompt_komt(tmp_path):
    m = grok_meetlat(bin=_nep_cli(tmp_path, stdout="{}"), timeout=30)
    with pytest.raises(ValueError, match="bouw_prompt"):
        m("Hier is een echt dossier van mevrouw Jansen.")
    assert not (tmp_path / "aanroep.json").exists()   # de CLI is niet eens gestart


# ---- uitval in de orchestratie ------------------------------------------

def _geredigeerd():
    dossiers = genereer_dossiers(_POP, seed=1)
    namen = {d.directe["PERSON"] for d in dossiers}

    def weg(tekst):
        for n in namen:
            tekst = tekst.replace(n, "###")
        return tekst

    return redigeer_dossiers(dossiers, weg)


def test_meet_herleidbaarheid_telt_uitval_apart_en_zegt_onvolledig():
    def half(prompt: str) -> Gok:
        if "migraine" in prompt.split("Kandidaten")[0]:
            return Gok(0, 1)
        return Gok(None, None, uitval="timeout")

    res = meet_herleidbaarheid(_POP, _geredigeerd(), "zorgcliënt", half)
    assert res["volledig"] is False
    assert res["uitval"] == {1: "timeout"}
    # De uitgevallen dossier telt niet als "niet herleid": noemer is 1, niet 2.
    assert res["score"]["dossiers"] == 1
    assert res["score"]["recall"] == 1.0


def test_volledige_uitval_geeft_geen_recall_van_nul():
    # Een verlopen login mag nooit lezen als "niets herleidbaar".
    res = meet_herleidbaarheid(
        _POP, _geredigeerd(), "zorgcliënt", lambda p: Gok(None, None, uitval="exitcode 1")
    )
    assert res["volledig"] is False
    assert res["score"]["recall"] is None
    assert res["gokken"] == {}


def test_meet_herleidbaarheid_neemt_herkomst_over(tmp_path):
    uit = json.dumps({"structuredOutput": {"persoon_id": None, "geschatte_k": 2}})
    m = grok_meetlat(bin=_nep_cli(tmp_path, stdout=uit), timeout=30)
    res = meet_herleidbaarheid(_POP, _geredigeerd(), "zorgcliënt", m)
    assert res["volledig"] is True
    assert res["herkomst"]["aanroepen"] == 2


def test_worst_case_met_uitval_is_een_ondergrens():
    waarheid = {0: 0, 1: 1, 2: 2}
    per_model = {"grok": {0: 0, 1: None}, "codex": {0: None, 2: None}}
    uitval = {"grok": [2], "codex": [1]}
    wc = combineer_worst_case(per_model, waarheid, uitval)
    assert wc["herleid_door_minstens_een"] == 1
    assert wc["onbeslist"] == 2          # 1 en 2: niemand herleid, maar één model viel uit
    assert wc["ondergrens"] is True
    assert wc["worst_case_recall"] == 1 / 3


def test_worst_case_zonder_uitval_is_geen_ondergrens():
    wc = combineer_worst_case({"grok": {0: 0, 1: None}}, {0: 0, 1: 1})
    assert wc["onbeslist"] == 0 and wc["ondergrens"] is False
