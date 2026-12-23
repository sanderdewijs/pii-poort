"""Guardtests voor het duurzame re-id-aggregaat en het CLI-contract uit §3.1.

Het JSONL-bestand overleeft de bewaartermijn. Daarom toetsen deze tests niet
alleen voorbeeldvelden, maar recursief de volledige sleutelruimte en alle
synthetische directe waarden: een toekomstige uitbreiding mag niet ongemerkt
dossiermateriaal duurzaam maken.
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

import pytest

import shadowlab.reid as reid
from shadowlab.__main__ import main
from shadowlab.reid import Gok
from shadowlab.reid.aggregaat import append_aggregaat, draai_meting, lees_aggregaten
from shadowlab.reid.dossier import genereer_dossiers
from shadowlab.reid.populatie import genereer_populatie
from shadowlab.report import REID_FILENAME
from shadowlab.retention import PRUNABLE_PATTERNS


class StandInMeetlat:
    """Voorspelbaar modelalternatief dat alleen synthetische prompts ziet."""

    def __init__(self, naam: str, gokken: list[Gok]) -> None:
        self.naam = naam
        self.gokken = iter(gokken)
        self.aanroepen = 0
        self.uitval: dict[str, int] = {}

    def __call__(self, prompt: str) -> Gok:
        assert "Alle data hieronder is synthetisch" in prompt
        self.aanroepen += 1
        gok = next(self.gokken)
        if gok.uitval:
            self.uitval[gok.uitval] = self.uitval.get(gok.uitval, 0) + 1
        return gok

    def herkomst(self) -> dict[str, object]:
        return {
            "meetlat": self.naam,
            "cli": f"fake-{self.naam}",
            "cli_versie": "test 1",
            "model_gevraagd": "stand-in",
            "model_gerapporteerd": ["stand-in"],
            "aanroepen": self.aanroepen,
            "uitval": dict(self.uitval),
            "kosten_usd": 0.0,
        }


def _naamredactor(namen: set[str]):
    def redact(tekst: str) -> str:
        for naam in namen:
            tekst = tekst.replace(naam, "###")
        return tekst

    return redact


def _fixture(n: int = 3, *, uitval: bool = False):
    populatie = genereer_populatie(n, seed=1)
    dossiers = genereer_dossiers(populatie, seed=1)
    namen = {dossier.directe["PERSON"] for dossier in dossiers}
    gokken = [Gok(i, 1) for i in range(n)]
    if uitval:
        gokken[-1] = Gok(None, None, uitval="timeout")
    meetlat = StandInMeetlat("test", gokken)
    record = draai_meting(
        n=n,
        seed=1,
        achtergrondkennis="zorgcliënt; grove demografie",
        meetlatten={"test": meetlat},
        redact_fn=_naamredactor(namen),
        gemeten_op="2026-09-30",
    )
    return record, dossiers


TOEGESTANE_SLEUTELS = {
    "schema",
    "gemeten_op",
    "populatie",
    "n",
    "seed",
    "regime",
    "datumoperator",
    "redact_date_time",
    "gliner",
    "score_threshold",
    "caps_rescan",
    "initials_rescan",
    "name_extend",
    "urldecode_rescan",
    "achtergrondkennis",
    "drempel",
    "dossiers",
    "k_verdeling",
    "k=1",
    "k<=5",
    "k<=10",
    "meetlatten",
    "herkomst",
    "meetlat",
    "cli",
    "cli_versie",
    "model_gevraagd",
    "model_gerapporteerd",
    "aanroepen",
    "uitval",
    "kosten_usd",
    "score",
    "pogingen",
    "raak",
    "precisie",
    "recall",
    "kalibratie",
    "geschat_herleidbaar",
    "echt_herleidbaar",
    "eens",
    "overeenstemming",
    "volledig",
    "worst_case",
    "modellen",
    "herleid_door_minstens_een",
    "onbeslist",
    "worst_case_recall",
    "ondergrens",
    "timeout",
}


def _alle_sleutels(waarde: object) -> set[str]:
    if isinstance(waarde, dict):
        return set(waarde) | set().union(*(_alle_sleutels(v) for v in waarde.values()))
    if isinstance(waarde, list):
        return set().union(*(_alle_sleutels(v) for v in waarde)) if waarde else set()
    return set()


def test_record_heeft_alleen_aggregaatsleutels_en_geen_dossierinhoud(tmp_path: Path) -> None:
    record, dossiers = _fixture()
    assert _alle_sleutels(record) <= TOEGESTANE_SLEUTELS
    assert "gokken" not in _alle_sleutels(record)
    assert append_aggregaat(tmp_path, record) == tmp_path / REID_FILENAME

    regel = (tmp_path / REID_FILENAME).read_text(encoding="utf-8")
    for dossier in dossiers:
        assert dossier.tekst not in regel
        for waarde in dossier.directe.values():
            assert waarde not in regel
    assert lees_aggregaten(tmp_path) == [record]


def test_uitval_wordt_alleen_als_telling_bewaard() -> None:
    record, _ = _fixture(uitval=True)
    assert record["meetlatten"][0]["herkomst"]["uitval"] == {"timeout": 1}
    assert record["volledig"] is False
    assert record["worst_case"]["onbeslist"] == 1
    assert record["worst_case"]["ondergrens"] is True


def test_reid_jsonl_valt_buiten_de_bewaartermijn() -> None:
    assert not any(fnmatch.fnmatch(REID_FILENAME, patroon) for patroon in PRUNABLE_PATTERNS)


# Welk datumregime de CLI aan de redactor doorgaf, per aanroep.
_REGIME_KEUZES: list[bool | None] = []


def _patch_cli(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tmp_path: Path,
    uitval: bool,
) -> dict[str, int]:
    populatie = genereer_populatie(2, seed=1)
    dossiers = genereer_dossiers(populatie, seed=1)
    namen = {dossier.directe["PERSON"] for dossier in dossiers}
    telling = {"fabriek": 0, "aanroepen": 0}

    def redactor(*, redact_date_time=None):
        _REGIME_KEUZES.append(redact_date_time)
        return _naamredactor(namen)

    def fabriek():
        telling["fabriek"] += 1
        gokken = [Gok(0, 1), Gok(None, None, uitval="timeout") if uitval else Gok(1, 1)]
        meetlat = StandInMeetlat("grok", gokken)

        def tel(prompt: str) -> Gok:
            telling["aanroepen"] += 1
            return meetlat(prompt)

        tel.herkomst = meetlat.herkomst  # type: ignore[attr-defined]
        return tel

    monkeypatch.setattr(reid, "standaard_redactor", redactor)
    monkeypatch.setattr(reid, "grok_meetlat", fabriek)
    monkeypatch.setenv("SHADOWLAB_REPORT_DIR", str(tmp_path))
    return telling


def test_droog_roept_geen_meetlat_aan_en_schrijft_niets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    telling = _patch_cli(monkeypatch, tmp_path=tmp_path, uitval=False)
    rc = main([
        "reid", "--n", "2", "--meetlat", "grok",
        "--achtergrondkennis", "testkennis", "--redact-date-time", "uit", "--droog",
    ])
    assert rc == 0
    assert telling == {"fabriek": 0, "aanroepen": 0}
    assert not (tmp_path / REID_FILENAME).exists()
    uitvoer = capsys.readouterr().out
    assert "k-verdeling" in uitvoer
    assert "modelaanroepen bij een echte run: 2" in uitvoer
    for dossier in genereer_dossiers(genereer_populatie(2, seed=1), seed=1):
        assert dossier.tekst not in uitvoer


@pytest.mark.parametrize(("uitval", "exitcode"), [(True, 1), (False, 0)])
def test_echte_run_schrijft_altijd_en_gebruikt_volledigheid_als_exitcode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    uitval: bool,
    exitcode: int,
) -> None:
    telling = _patch_cli(monkeypatch, tmp_path=tmp_path, uitval=uitval)
    rc = main([
        "reid", "--n", "2", "--meetlat", "grok",
        "--achtergrondkennis", "testkennis", "--redact-date-time", "uit",
    ])
    assert rc == exitcode
    assert telling == {"fabriek": 1, "aanroepen": 2}
    records = lees_aggregaten(tmp_path)
    assert len(records) == 1
    assert records[0]["volledig"] is (not uitval)
    assert "modelaanroepen: 2" in capsys.readouterr().out


# ---- regime: afgeleid uit de redactor, nooit aangenomen -------------------

def test_redactor_zonder_regime_geeft_regime_onbekend():
    # De stand-in meldt geen regime; het record mag dan geen productieregime aannemen.
    record, _ = _fixture()
    assert record["regime"] is None


def test_regime_komt_van_de_redactor_en_alleen_bekende_sleutels():
    from shadowlab.reid.redactie import Redactor

    populatie = genereer_populatie(3, seed=1)
    namen = {d.directe["PERSON"] for d in genereer_dossiers(populatie, seed=1)}
    redactor = Redactor(
        _naamredactor(namen),
        {"redact_date_time": True, "datumoperator": "geen", "gliner": False,
         "onbekend_veld": "mag er niet in"},
    )
    record = draai_meting(
        n=3, seed=1, achtergrondkennis="x",
        meetlatten={"test": StandInMeetlat("test", [Gok(i, 1) for i in range(3)])},
        redact_fn=redactor, gemeten_op="2026-09-30",
    )
    assert record["regime"] == {"redact_date_time": True, "datumoperator": "geen",
                                "gliner": False}


def test_redact_date_time_is_verplicht(tmp_path, monkeypatch):
    # Het datumregime is een bewuste keuze, net als de achtergrondkennis: geen
    # stille default, want .env kan iets anders zeggen dan het productieregime.
    _patch_cli(monkeypatch, tmp_path=tmp_path, uitval=False)
    with pytest.raises(SystemExit) as exc:
        main(["reid", "--n", "2", "--meetlat", "grok",
              "--achtergrondkennis", "x", "--droog"])
    assert exc.value.code == 2


@pytest.mark.parametrize(("waarde", "verwacht"), [("uit", False), ("aan", True)])
def test_redact_date_time_bereikt_de_redactor(tmp_path, monkeypatch, waarde, verwacht):
    _patch_cli(monkeypatch, tmp_path=tmp_path, uitval=False)
    _REGIME_KEUZES.clear()
    main(["reid", "--n", "2", "--meetlat", "grok", "--achtergrondkennis", "x",
          "--redact-date-time", waarde, "--droog"])
    assert [verwacht] == _REGIME_KEUZES
