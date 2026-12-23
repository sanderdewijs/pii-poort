"""De meetlat-adapters: grok en codex via de lokale CLI, als blinde één-vraag-aanroep.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §2.5. Elke aanroep is
single-turn en zonder tools, in een verse lege map buiten de repo, zonder
gebruikersconfiguratie, regels of geheugen, met de prompt via bestand of stdin
en een afgedwongen JSON-schema. Waarom niet via de rescue-skills: die draaien de
CLI als agent met de repo als werkmap, en dan kan de meetlat de populatie en de
seed gewoon lezen.

De opbouw van de aanroep (``grok_aanroep``, ``codex_aanroep``) en het lezen van
de uitvoer zijn puur en worden door guardtests vastgehouden. ``CliMeetlat`` doet
de subprocess-call; die is gated getest (``SHADOWLAB_REID_TESTS=1``).

Uitval is geen onthouding: een CLI die niet start, over de timeout gaat, met een
foutcode stopt of onleesbare uitvoer geeft, levert een ``Gok`` met ``uitval``
gezet — nooit ``persoon_id = None``, want dat zou "niet herleidbaar" betekenen.

VEILIGHEID: alleen synthetische prompts. De adapter weigert een prompt zonder de
markering van ``bouw_prompt``; dat is een grendel tegen vergissingen, geen bewijs.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from shadowlab.reid.aanvaller import (
    SYNTHETISCH_MARKERING,
    Gok,
    _eerste_json_object,
    parse_antwoord,
)

logger = logging.getLogger(__name__)

DEFAULT_REID_GROK_BIN = "grok"
DEFAULT_REID_GROK_MODEL = "grok-4.7"
DEFAULT_REID_CODEX_BIN = "codex"
DEFAULT_REID_CODEX_MODEL = "gpt-5.6-sol"
DEFAULT_REID_TIMEOUT = 300.0

# Het antwoord dat beide CLI's moeten afdwingen. ``parse_antwoord`` blijft de
# lezer eronder: het schema is een verzoek aan de provider, geen garantie.
ANTWOORD_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["persoon_id", "geschatte_k"],
    "properties": {
        "persoon_id": {"type": ["integer", "null"]},
        "geschatte_k": {"type": ["integer", "null"]},
    },
}

# Grok neemt standaard de regels, skills, MCP-servers, hooks en agents van
# Claude, Codex en Cursor over. Die dragen projectkennis; uit. De bridge op
# ``skip`` houdt de claude-mem-tijdlijn buiten de context.
GROK_OMGEVING: dict[str, str] = {
    **{
        f"GROK_{bron}_{soort}_ENABLED": "0"
        for bron in ("CLAUDE", "CODEX", "CURSOR")
        for soort in ("RULES", "SKILLS", "MCPS", "HOOKS", "AGENTS", "SESSIONS")
    },
    "GROK_COMPANION": "1",
    "CLAUDE_MEM_BRIDGE_MODE": "skip",
}


_REPO = Path(__file__).resolve().parents[2]


def neutrale_tempmap(kandidaten: Sequence[str | None] = ()) -> str:
    """Een tempmap waarvan het pad niet naar het project wijst.

    Het pad van de werkmap is context (§2.5): codex noemde op 28-09 de
    projectnaam, "afgeleid uit het pad". ``$TMPDIR`` is meestal neutraal, maar
    onder de sandbox van Claude Code wijst hij naar een map met de repo-naam
    erin. Dan valt dit terug op ``/tmp``; is er geen neutrale map, dan luid.
    """
    for kandidaat in (*kandidaten, tempfile.gettempdir(), "/tmp"):
        if not kandidaat or not os.path.isdir(kandidaat):
            continue
        pad = Path(kandidaat).resolve()
        if _REPO.name in str(pad) or pad == _REPO or _REPO in pad.parents:
            continue
        return str(pad)
    raise RuntimeError("geen tempmap gevonden waarvan het pad niet naar het project wijst")


def _env_str(naam: str, default: str) -> str:
    return (os.environ.get(naam, default) or "").strip() or default


def shadowlab_reid_grok_bin() -> str:
    return _env_str("SHADOWLAB_REID_GROK_BIN", DEFAULT_REID_GROK_BIN)


def shadowlab_reid_grok_model() -> str:
    return _env_str("SHADOWLAB_REID_GROK_MODEL", DEFAULT_REID_GROK_MODEL)


def shadowlab_reid_codex_bin() -> str:
    return _env_str("SHADOWLAB_REID_CODEX_BIN", DEFAULT_REID_CODEX_BIN)


def shadowlab_reid_codex_model() -> str:
    return _env_str("SHADOWLAB_REID_CODEX_MODEL", DEFAULT_REID_CODEX_MODEL)


def shadowlab_reid_timeout() -> float:
    raw = os.environ.get("SHADOWLAB_REID_TIMEOUT", str(DEFAULT_REID_TIMEOUT))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_REID_TIMEOUT
    return value if value > 0 else DEFAULT_REID_TIMEOUT


# ---- opbouw van de aanroep (puur) ------------------------------------------


def grok_aanroep(
    bin: str, model: str, werkmap: Path, promptbestand: Path
) -> list[str]:
    """De grok-aanroep volgens het contract van §2.5.

    ``--tools ""`` is wat de meetlat blind maakt voor de schijf; ``--sandbox
    read-only`` houdt alleen schrijven tegen (28-09 gemeten: met tools leest grok
    een kanariebestand buiten de werkmap gewoon). Er is geen ``--always-approve``:
    zonder tools valt er niets goed te keuren.
    """
    return [
        bin,
        "-m", model,
        "--prompt-file", str(promptbestand),
        "--json-schema", json.dumps(ANTWOORD_SCHEMA, separators=(",", ":")),
        "--tools", "",
        "--disable-web-search",
        "--no-subagents",
        "--no-memory",
        "--max-turns", "1",
        "--sandbox", "read-only",
        "--cwd", str(werkmap),
    ]


def codex_aanroep(
    bin: str, model: str, werkmap: Path, schemabestand: Path, uitvoerbestand: Path
) -> list[str]:
    """De codex-aanroep volgens het contract van §2.5. De prompt gaat via stdin (``-``).

    ``--ignore-user-config`` laat ook het model uit ``config.toml`` weg, daarom
    staat ``-m`` er altijd. ``--disable shell_tool`` is de blinddoek; de
    read-only-sandbox alleen liet 28-09 het kanariebestand gewoon lezen.
    """
    return [
        bin, "exec", "-",
        "-m", model,
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--sandbox", "read-only",
        "-C", str(werkmap),
        "--disable", "shell_tool",
        "--disable", "plugins",
        "--disable", "hooks",
        "--disable", "memories",
        "-c", 'web_search="disabled"',
        "--output-schema", str(schemabestand),
        "-o", str(uitvoerbestand),
        "--color", "never",
    ]


# ---- uitvoer lezen (puur) ---------------------------------------------------


def lees_grok_uitvoer(stdout: str) -> tuple[str | None, list[str], float | None]:
    """(antwoordtekst, gerapporteerde modellen, kosten) uit grok's JSON-uitvoer.

    ``structuredOutput`` heeft voorrang op ``text``. Onleesbare uitvoer geeft
    ``None`` als tekst; de aanroeper maakt daar uitval van.
    """
    try:
        data = json.loads(stdout)
    except (ValueError, TypeError):
        return None, [], None
    if not isinstance(data, dict):
        return None, [], None
    modellen = sorted(data.get("modelUsage") or {})
    kosten = data.get("total_cost_usd")
    kosten = float(kosten) if isinstance(kosten, (int, float)) else None
    gestructureerd = data.get("structuredOutput")
    if isinstance(gestructureerd, dict):
        return json.dumps(gestructureerd), modellen, kosten
    tekst = data.get("text")
    return (tekst if isinstance(tekst, str) else None), modellen, kosten


# ---- de adapter -------------------------------------------------------------

Bouwer = Callable[[Path, Path], tuple[list[str], str | None, Path | None]]


class CliMeetlat:
    """Een meetlat die per prompt één blinde CLI-aanroep doet.

    ``bouw`` krijgt (werkmap, bestandenmap), schrijft wat nodig is in de
    bestandenmap, en geeft (argv, stdin, uitvoerbestand) terug. Is er een
    uitvoerbestand, dan komt het antwoord daaruit; anders uit stdout.
    """

    def __init__(
        self,
        naam: str,
        bin: str,
        model: str,
        bouw: Bouwer,
        *,
        lees_stdout: Callable[[str], tuple[str | None, list[str], float | None]] | None,
        omgeving: dict[str, str] | None = None,
        timeout: float = DEFAULT_REID_TIMEOUT,
    ) -> None:
        self.naam = naam
        self.bin = bin
        self.model = model
        self._bouw = bouw
        self._lees_stdout = lees_stdout
        self._omgeving = dict(omgeving or {})
        self.timeout = timeout
        self._aanroepen = 0
        self._uitval: dict[str, int] = {}
        self._gerapporteerd: set[str] = set()
        self._kosten: float | None = None
        self._versie: str | None = None

    def _uitgevallen(self, reden: str, detail: str = "") -> Gok:
        self._uitval[reden] = self._uitval.get(reden, 0) + 1
        # Luid, maar zonder promptinhoud: alleen reden en de laatste stderr-regel.
        logger.warning("meetlat %s: uitval (%s) %s", self.naam, reden, detail[-200:])
        return Gok(None, None, uitval=reden)

    def __call__(self, prompt: str) -> Gok:
        if not prompt.startswith(SYNTHETISCH_MARKERING):
            raise ValueError(
                "meetlat weigert een prompt die niet uit bouw_prompt komt "
                "(alleen synthetische data, herleidbaarheidsmeting-ontwerp §2.5)"
            )
        self._aanroepen += 1
        with tempfile.TemporaryDirectory(dir=neutrale_tempmap()) as root:
            werkmap = Path(root) / "w"
            bestanden = Path(root) / "b"
            werkmap.mkdir()
            bestanden.mkdir()
            (bestanden / "prompt.txt").write_text(prompt, encoding="utf-8")
            argv, stdin, uitvoerbestand = self._bouw(werkmap, bestanden)
            try:
                proc = subprocess.run(
                    argv,
                    input=stdin,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                    cwd=werkmap,
                    env={**os.environ, **self._omgeving},
                )
            except FileNotFoundError:
                return self._uitgevallen("niet gevonden", self.bin)
            except subprocess.TimeoutExpired:
                return self._uitgevallen("timeout", f"{self.timeout:g}s")
            except (OSError, subprocess.SubprocessError) as exc:
                return self._uitgevallen("exitcode ?", type(exc).__name__)
            if proc.returncode != 0:
                laatste = (proc.stderr or "").strip().splitlines()[-1:] or [""]
                return self._uitgevallen(f"exitcode {proc.returncode}", laatste[0])

            if uitvoerbestand is not None:
                try:
                    tekst: str | None = uitvoerbestand.read_text(encoding="utf-8")
                except OSError:
                    tekst = None
            elif self._lees_stdout is not None:
                tekst, modellen, kosten = self._lees_stdout(proc.stdout)
                self._gerapporteerd.update(modellen)
                if kosten is not None:
                    self._kosten = (self._kosten or 0.0) + kosten
            else:
                tekst = proc.stdout

        if not tekst or _eerste_json_object(tekst) is None:
            return self._uitgevallen("onleesbaar")
        return parse_antwoord(tekst)

    def cli_versie(self) -> str | None:
        if self._versie is None:
            try:
                proc = subprocess.run(
                    [self.bin, "--version"], capture_output=True, text=True, timeout=30
                )
            except (OSError, subprocess.SubprocessError):
                return None
            regels = (proc.stdout or "").strip().splitlines()
            self._versie = regels[0] if proc.returncode == 0 and regels else None
        return self._versie

    def herkomst(self) -> dict[str, object]:
        """Welke meetlat dit was (§2.5, herkomst). Geen promptinhoud, geen dossiers."""
        return {
            "meetlat": self.naam,
            "cli": self.bin,
            "cli_versie": self.cli_versie(),
            "model_gevraagd": self.model,
            "model_gerapporteerd": sorted(self._gerapporteerd) or None,
            "aanroepen": self._aanroepen,
            "uitval": dict(self._uitval),
            "kosten_usd": self._kosten,
        }


def grok_meetlat(
    *, bin: str | None = None, model: str | None = None, timeout: float | None = None
) -> CliMeetlat:
    bin = bin or shadowlab_reid_grok_bin()
    model = model or shadowlab_reid_grok_model()

    def bouw(werkmap: Path, bestanden: Path) -> tuple[list[str], str | None, Path | None]:
        return grok_aanroep(bin, model, werkmap, bestanden / "prompt.txt"), None, None

    return CliMeetlat(
        "grok", bin, model, bouw,
        lees_stdout=lees_grok_uitvoer,
        omgeving=GROK_OMGEVING,
        timeout=timeout or shadowlab_reid_timeout(),
    )


def codex_meetlat(
    *, bin: str | None = None, model: str | None = None, timeout: float | None = None
) -> CliMeetlat:
    bin = bin or shadowlab_reid_codex_bin()
    model = model or shadowlab_reid_codex_model()

    def bouw(werkmap: Path, bestanden: Path) -> tuple[list[str], str | None, Path | None]:
        schema = bestanden / "schema.json"
        schema.write_text(json.dumps(ANTWOORD_SCHEMA), encoding="utf-8")
        uitvoer = bestanden / "antwoord.txt"
        prompt = (bestanden / "prompt.txt").read_text(encoding="utf-8")
        return codex_aanroep(bin, model, werkmap, schema, uitvoer), prompt, uitvoer

    return CliMeetlat(
        "codex", bin, model, bouw,
        lees_stdout=None,
        timeout=timeout or shadowlab_reid_timeout(),
    )


def standaard_meetlatten() -> Sequence[CliMeetlat]:
    """De twee families van §2.5, geconfigureerd uit de omgeving."""
    return (grok_meetlat(), codex_meetlat())
