"""decide(): één state, meerdere vragen, en wat er gebeurt als het misgaat.

De foutpaden zijn hier het leeuwendeel, want dat is wat het verschil maakt
tussen een laag die stil uitvalt en een laag die dat zegt. Zie
docs/decide-ontwerp.md §3.4, §4.1 en §6.4.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from decide.backend import (
    BackendError,
    IncompleteLabels,
    LowLabelMass,
    ScoreResult,
    Timeout,
)
from decide.core import SKIP_REASONS, CalibrationMismatch, Choice, Gate, calibration_key, decide
from decide.schema import load_schema

ROLLEN = ("CLIENT", "WEDERPARTIJ", "GEMACHTIGDE", "GETUIGE", "DERDE", "GEEN")


class FakeBackend:
    """Geeft een verdeling terug per aanroep, of gooit wat je meegeeft."""

    def __init__(self, *uitkomsten) -> None:
        self.uitkomsten = list(uitkomsten)
        self.prompts: list[str] = []

    def apply_template(self, user_message: str) -> str:
        return f"<|user|>{user_message}<|assistant|>"

    def score(self, prompt: str, letters: tuple[str, ...], grammar: str) -> ScoreResult:
        self.prompts.append(prompt)
        uitkomst = self.uitkomsten.pop(0)
        if isinstance(uitkomst, BackendError):
            raise uitkomst
        return ScoreResult(
            probs=dict(zip(letters, uitkomst, strict=True)),
            label_mass=0.98,
            prompt_tokens=412,
            prefix_cache_hit=True,
            ms=96.0,
        )


def _kansen(**per_label: float) -> list[float]:
    return [per_label.get(label, 0.0) for label in ROLLEN]


def test_kiest_het_label_met_de_meeste_massa() -> None:
    backend = FakeBackend(_kansen(CLIENT=0.79, DERDE=0.12, WEDERPARTIJ=0.09))

    result = decide(
        "Cliënt jan jansen klaagt over z'n buurman piet.",
        [Choice(id="rol", schema="pii.rol.v1", subject="jan jansen")],
        backend=backend,
    )
    antwoord = result.answers["rol"]

    assert antwoord.kind == "choice"
    assert antwoord.value == "CLIENT"
    assert antwoord.runner_up == "DERDE"
    assert antwoord.margin == pytest.approx(0.67)


def test_geeft_geen_kans_zolang_er_geen_kalibratie_is() -> None:
    """§3.3 en §6.4: ongekalibreerd is het een rangschikking, geen betrouwbaarheid.

    De softmaxwaarde uitdelen als `p` is de makkelijkste manier om dit systeem
    betrouwbaar te laten lijken terwijl het dat niet is."""
    backend = FakeBackend(_kansen(CLIENT=0.79, DERDE=0.21))

    antwoord = decide("tekst", [Choice(id="rol", schema="pii.rol.v1")],
        backend=backend).answers["rol"]

    assert antwoord.calibrated is False
    assert antwoord.p is None
    assert antwoord.rank[:2] == ["CLIENT", "DERDE"]


def test_de_state_staat_vooraan_in_de_prompt() -> None:
    """Anders is hij geen herbruikbare prefix en vervalt de winst van §8.3."""
    backend = FakeBackend(_kansen(CLIENT=1.0))

    decide("DE STATE", [Choice(id="rol", schema="pii.rol.v1", subject="Jan")], backend=backend)

    prompt = backend.prompts[0]
    assert prompt.index("DE STATE") < prompt.index("A = de cliënt")


def test_meerdere_vragen_delen_dezelfde_state() -> None:
    backend = FakeBackend(_kansen(CLIENT=1.0), _kansen(WEDERPARTIJ=1.0))

    result = decide(
        "Jan klaagt over Piet.",
        [
            Choice(id="rol_jan", schema="pii.rol.v1", subject="Jan"),
            Choice(id="rol_piet", schema="pii.rol.v1", subject="Piet"),
        ],
        backend=backend,
    )

    assert result.answers["rol_jan"].value == "CLIENT"
    assert result.answers["rol_piet"].value == "WEDERPARTIJ"
    assert all("Jan klaagt over Piet." in p for p in backend.prompts)
    assert result.report["prefix_cache_hit"] is True


class TestUitval:
    """§3.4: uitval levert de default op plus een reden, nooit een gok."""

    @pytest.mark.parametrize(
        ("fout", "reden"),
        [
            (Timeout("traag"), "timeout"),
            (IncompleteLabels("gat"), "incomplete_labels"),
            (LowLabelMass("elders"), "low_label_mass"),
        ],
    )
    def test_valt_terug_op_de_default_met_een_reden(self, fout, reden) -> None:
        result = decide("tekst", [Choice(id="rol", schema="pii.rol.v1")], backend=FakeBackend(fout))
        antwoord = result.answers["rol"]

        assert antwoord.value == "GEEN"
        assert antwoord.skipped == reden
        assert antwoord.p is None
        assert result.report["skipped"] == ["rol"]

    def test_de_redencodes_zijn_gesloten(self) -> None:
        result = decide(
            "tekst", [Choice(id="rol", schema="pii.rol.v1")], backend=FakeBackend(Timeout("x"))
        )
        assert result.answers["rol"].skipped in SKIP_REASONS

    def test_een_uitgevallen_vraag_blokkeert_de_andere_niet(self) -> None:
        backend = FakeBackend(Timeout("traag"), _kansen(WEDERPARTIJ=1.0))

        result = decide(
            "tekst",
            [
                Choice(id="een", schema="pii.rol.v1", subject="Jan"),
                Choice(id="twee", schema="pii.rol.v1", subject="Piet"),
            ],
            backend=backend,
        )

        assert result.answers["een"].skipped == "timeout"
        assert result.answers["twee"].value == "WEDERPARTIJ"


def test_weigert_ongekalibreerd_te_draaien_als_er_wel_een_kalibratie_ligt(tmp_path: Path) -> None:
    """De stilste denkbare fout: een gefit bestand op schijf dat niemand toepast.
    De uitvoer ziet er dan precies hetzelfde uit als gekalibreerd."""
    schema = load_schema("pii.rol.v1")
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "pii.rol.v1.toml").write_text(
        schema.prompt_path.parent.joinpath("pii.rol.v1.toml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (tmp_path / "schemas" / "pii.rol.v1.prompt.md").write_text(schema.template, encoding="utf-8")
    kalibraties = tmp_path / "calibration"
    kalibraties.mkdir()
    sleutel = calibration_key(schema, "qwen3-4b-instruct-2507", "Q4_K_M")
    (kalibraties / f"{sleutel}.toml").write_text('schema = "pii.rol.v1"\n', encoding="utf-8")

    with pytest.raises(CalibrationMismatch, match="geen calibrator"):
        decide(
            "tekst",
            [Choice(id="rol", schema="pii.rol.v1")],
            backend=FakeBackend(_kansen(CLIENT=1.0)),
            home=tmp_path,
        )


def test_rapport_draagt_de_kalibratiesleutel() -> None:
    result = decide(
        "tekst", [Choice(id="rol", schema="pii.rol.v1")], backend=FakeBackend(_kansen(CLIENT=1.0))
    )

    sleutel = result.report["calibration_key"]
    assert sleutel.startswith("pii.rol.v1__")
    assert sleutel.endswith(load_schema("pii.rol.v1").labelset_hash)


def test_gate_geeft_een_boolean_op_basis_van_true_label(tmp_path: Path) -> None:
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "t.gate.v1.toml").write_text(
        'id = "t.gate.v1"\nkind = "gate"\nlabels = ["JA", "NEE"]\ndefault = "NEE"\n'
        'true_label = "JA"\nprompt = "schemas/t.gate.v1.prompt.md"\n\n'
        '[betekenis]\nJA = "wel rommelig"\nNEE = "niet rommelig"\n',
        encoding="utf-8",
    )
    (tmp_path / "schemas" / "t.gate.v1.prompt.md").write_text(
        "{state}\n\nIs deze invoer rommelig?\n\n{choices}\n\nLabel:\n", encoding="utf-8"
    )

    class TweeLabels(FakeBackend):
        def score(self, prompt, letters, grammar):
            return ScoreResult(
                probs={"A": 0.71, "B": 0.29},
                label_mass=0.94,
                prompt_tokens=None,
                prefix_cache_hit=None,
                ms=1.0,
            )

    antwoord = decide(
        "mn client jan jansen", [Gate(id="rommelig", schema="t.gate.v1")],
        backend=TweeLabels(), home=tmp_path,
    ).answers["rommelig"]

    assert antwoord.kind == "gate"
    assert antwoord.value is True
    assert antwoord.calibrated is False


def test_rapport_draagt_de_laagste_label_mass() -> None:
    """Eén slechte vraag mag niet wegvallen achter een goed gemiddelde, dus het
    rapport toont het minimum en niet het gemiddelde."""
    result = decide(
        "tekst",
        [
            Choice(id="een", schema="pii.rol.v1", subject="Jan"),
            Choice(id="twee", schema="pii.rol.v1", subject="Piet"),
        ],
        backend=FakeBackend(_kansen(CLIENT=1.0), _kansen(DERDE=1.0)),
    )

    assert result.report["label_mass"] == pytest.approx(0.98)
