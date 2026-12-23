"""Nachtelijk scoren met decide(): alleen de verdeling blijft, en luid bij uitval.

Aanleiding: de meetset krimpt met de retentie mee.
Deze tests bewaken vooral wat er níet in het scorebestand mag (tekst),
dat een kandidaat maar één keer per meetsleutel gescoord wordt, en dat uitval
van ``llama-server`` niets stils oplevert.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from decide.backend import BackendError, LowLabelMass, ScoreResult, Timeout, Unreachable
from shadowlab.__main__ import main
from shadowlab.decide_scores import (
    EXIT_OK,
    EXIT_SETUP_BROKEN,
    EXIT_UNREACHABLE,
    ScoreWriteError,
    append_scores,
    collect_candidates,
    decide_scores_path,
    load_scores,
    mark_subject,
    run,
    scored_keys,
)
from shadowlab.review import append_verdict, verdicts_path

CANARY_NAAM = "Zr4kq Vondelbrugh"
"""Komt nergens anders voor; staat als kandidaat in elke fixture-snippet."""
CANARY_CONTEXT = "Xq7pl-context"
BATCH = "shadow-batch-20260922T210000Z"
NU = datetime(2026, 9, 22, 21, 45, tzinfo=UTC)


class FakeBackend:
    """Zelfde vorm als in test_decide_core, plus ``health()``."""

    def __init__(self, *uitkomsten, bereikbaar: bool = True) -> None:
        self.uitkomsten = list(uitkomsten)
        self.bereikbaar = bereikbaar
        self.prompts: list[str] = []

    def health(self) -> None:
        if not self.bereikbaar:
            raise Unreachable("llama-server op http://127.0.0.1:8081 niet bereikbaar")

    def apply_template(self, user_message: str) -> str:
        return f"<|user|>{user_message}<|assistant|>"

    def score(self, prompt: str, letters: tuple[str, ...], grammar: str) -> ScoreResult:
        self.prompts.append(prompt)
        uitkomst = self.uitkomsten.pop(0) if self.uitkomsten else (0.7, 0.3)
        if isinstance(uitkomst, BackendError):
            raise uitkomst
        return ScoreResult(
            probs=dict(zip(letters, uitkomst, strict=True)),
            label_mass=0.98,
            prompt_tokens=120,
            prefix_cache_hit=None,
            ms=42.0,
        )


def _snippet(kandidaat: str = CANARY_NAAM) -> str:
    # De span begint op 30 in de snippet, zoals de analyselagen knippen.
    return f"{CANARY_CONTEXT:<30}{kandidaat} en verder {CANARY_CONTEXT}"


def _finding(**overrides: object) -> dict:
    kandidaat = str(overrides.pop("kandidaat", CANARY_NAAM))
    row: dict = {
        "request_id": "req-1",
        "layer": "presidio",
        "type": "PERSON",
        "start": 100,
        "end": 100 + len(kandidaat),
        "snippet": _snippet(kandidaat),
        "score": 0.9,
        "canary": False,
    }
    row.update(overrides)
    return row


def _write_batch(findings_dir: Path, batch_id: str, findings: list[dict],
                 *, stream: str = "productie") -> None:
    findings_dir.mkdir(parents=True, exist_ok=True)
    (findings_dir / f"summary-{batch_id}.json").write_text(
        json.dumps({"batch_id": batch_id, "stream": stream}), encoding="utf-8"
    )
    (findings_dir / f"findings-{batch_id}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in findings), encoding="utf-8"
    )


@pytest.fixture
def mappen(tmp_path: Path) -> tuple[Path, Path]:
    findings_dir, review_dir = tmp_path / "findings", tmp_path / "review"
    _write_batch(findings_dir, BATCH, [
        _finding(),
        _finding(request_id="req-2", kandidaat="Buurman Kw9zx", type="PERSON", layers=None),
    ])
    return findings_dir, review_dir


# ------------------------------------------------------------- geen tekst


def test_er_komt_geen_tekst_in_het_scorebestand(mappen, capsys) -> None:
    """De reden dat dit bestand de retentie mag overleven."""
    findings_dir, review_dir = mappen
    # Een verdict op req-1 mag niet uitmaken: ook beoordeelde kandidaten
    # krijgen een score, want dát is de kalibratieset.
    append_verdict(verdicts_path(review_dir), {
        "batch_id": BATCH, "request_id": "req-1", "target": "residual", "span": [100, 117],
        "type": "PERSON", "layers": ["presidio"], "verdict": "lek",
        "reviewed_at": "2026-09-22T12:00:00+00:00",
    })
    backend = FakeBackend((0.8, 0.2), (0.1, 0.9))

    rc = run(findings_dir, review_dir, backend=backend, now=NU)

    assert rc == EXIT_OK, capsys.readouterr().out
    pad = decide_scores_path(review_dir)
    inhoud = pad.read_text(encoding="utf-8")
    for tekst in (CANARY_NAAM, CANARY_CONTEXT, "Buurman", "Kw9zx", "«"):
        assert tekst not in inhoud, f"{tekst!r} lekt in {pad.name}"
    assert CANARY_NAAM in backend.prompts[0], "het model moet de kandidaat wél zien"

    rijen = load_scores(pad)
    assert [r["request_id"] for r in rijen] == ["req-1", "req-2"]
    eerste = rijen[0]
    assert eerste["batch_id"] == BATCH and eerste["span"] == [100, 117]
    assert eerste["schema"] == "pii.restlek.v1"
    assert eerste["probs"] == {"LEK": 0.8, "VALS_ALARM": 0.2}
    assert eerste["label_mass"] == 0.98 and eerste["skipped"] is None
    assert eerste["ts"] == NU.isoformat()
    for veld in ("model", "quant", "labelset_hash", "prompt_hash"):
        assert eerste[veld]
    uit = capsys.readouterr().out
    assert "2  gescoord" in uit


def test_schrijver_weigert_tekstvelden(tmp_path: Path) -> None:
    pad = tmp_path / "decide_scores.jsonl"
    goed = {"batch_id": BATCH, "request_id": "r", "span": [1, 2], "probs": {"LEK": 1.0}}
    assert append_scores(pad, [goed]) == 1
    for veld in ("snippet", "kandidaat", "state", "prompt", "subject", "text"):
        with pytest.raises(ScoreWriteError):
            append_scores(pad, [{**goed, veld: "tekst"}])
    assert len(load_scores(pad)) == 1, "een geweigerde batch schrijft niets"


# ------------------------------------------------------------- één keer


def test_tweede_nacht_scoort_niets_opnieuw(mappen, capsys) -> None:
    findings_dir, review_dir = mappen
    assert run(findings_dir, review_dir, backend=FakeBackend(), now=NU) == EXIT_OK
    tweede = FakeBackend()

    assert run(findings_dir, review_dir, backend=tweede, now=NU) == EXIT_OK

    assert tweede.prompts == []
    assert len(load_scores(decide_scores_path(review_dir))) == 2
    assert "2  al gescoord" in capsys.readouterr().out


def test_overgeslagen_kandidaat_komt_de_volgende_nacht_terug(mappen) -> None:
    """Een ``skipped``-regel telt niet als gescoord; de storing laat een spoor na."""
    findings_dir, review_dir = mappen
    run(findings_dir, review_dir, backend=FakeBackend((0.6, 0.4), Timeout("traag")), now=NU)
    rijen = load_scores(decide_scores_path(review_dir))
    assert [r["skipped"] for r in rijen] == [None, "timeout"]
    assert rijen[1]["probs"] is None
    assert len(scored_keys(rijen)) == 1

    tweede = FakeBackend((0.2, 0.8))
    run(findings_dir, review_dir, backend=tweede, now=NU)

    rijen = load_scores(decide_scores_path(review_dir))
    assert len(rijen) == 3 and len(tweede.prompts) == 1
    assert rijen[2]["request_id"] == "req-2" and rijen[2]["probs"] == {"LEK": 0.2, "VALS_ALARM": 0.8}


def test_ander_model_is_een_nieuw_experiment(mappen, monkeypatch: pytest.MonkeyPatch) -> None:
    """De meetsleutel uit decide-ontwerp §7.1: model erin, dus opnieuw scoren."""
    findings_dir, review_dir = mappen
    run(findings_dir, review_dir, backend=FakeBackend(), now=NU)
    monkeypatch.setenv("DECIDE_MODEL", "gemma-3-4b-it")
    tweede = FakeBackend()

    run(findings_dir, review_dir, backend=tweede, now=NU)

    assert len(tweede.prompts) == 2
    modellen = {r["model"] for r in load_scores(decide_scores_path(review_dir))}
    assert modellen == {"qwen3-4b-instruct-2507", "gemma-3-4b-it"}


# --------------------------------------------------------- welke kandidaten


def test_alleen_residuals_uit_productiestromen(tmp_path: Path) -> None:
    findings_dir = tmp_path / "findings"
    _write_batch(findings_dir, BATCH, [
        _finding(),
        _finding(request_id="req-canary-kind", kind="redactor_miss"),
        _finding(request_id="req-canary-flag", canary=True),
        _finding(request_id="req-redaction", kind="redaction"),
        _finding(request_id="req-masker", kandidaat="##########"),
    ])
    _write_batch(findings_dir, "shadow-batch-20260921T210000Z",
                 [_finding(request_id="req-in-canarystroom")], stream="canary")

    kandidaten = collect_candidates(findings_dir)

    assert [k["request_id"] for k in kandidaten] == ["req-1"]
    assert kandidaten[0]["target"] == "residual"


def test_twee_lagen_op_een_span_zijn_een_kandidaat(tmp_path: Path) -> None:
    findings_dir = tmp_path / "findings"
    _write_batch(findings_dir, BATCH, [_finding(), _finding(layer="gliner", score=0.5)])

    kandidaten = collect_candidates(findings_dir)

    assert len(kandidaten) == 1
    assert kandidaten[0]["layers"] == ["gliner", "presidio"]


def test_markering_volgt_de_snippetoffset() -> None:
    """Dezelfde rekensom als de review en de backtest: span begint op min(30, start)."""
    laat = {"snippet": _snippet(), "span": [100, 100 + len(CANARY_NAAM)]}
    state, subject = mark_subject(laat)
    assert subject == CANARY_NAAM
    assert state == f"{CANARY_CONTEXT:<30}«{CANARY_NAAM}» en verder {CANARY_CONTEXT}"

    vroeg = {"snippet": f"Hoi {CANARY_NAAM} hier", "span": [4, 4 + len(CANARY_NAAM)]}
    assert mark_subject(vroeg) == (f"Hoi «{CANARY_NAAM}» hier", CANARY_NAAM)

    assert mark_subject({"snippet": "kort", "span": [100, 140]}) is None
    assert mark_subject({"snippet": _snippet(), "span": [100, 100]}) is None


# ------------------------------------------------------------- luid falen


def test_server_onbereikbaar_schrijft_niets_en_is_luid(mappen, capsys) -> None:
    findings_dir, review_dir = mappen

    rc = run(findings_dir, review_dir, backend=FakeBackend(bereikbaar=False), now=NU)

    assert rc == EXIT_UNREACHABLE
    assert not decide_scores_path(review_dir).exists()
    uit = capsys.readouterr().out
    assert "NIET GESCOORD" in uit and "2 kandidaten wachten" in uit


def test_te_veel_overgeslagen_is_de_opstelling_en_geen_meting(mappen, capsys) -> None:
    """Het spiegelbeeld van een run vol low_label_mass: rijen wél bewaren, wel exit 2."""
    findings_dir, review_dir = mappen
    backend = FakeBackend(LowLabelMass("massa elders"), LowLabelMass("massa elders"))

    rc = run(findings_dir, review_dir, backend=backend, now=NU)

    assert rc == EXIT_SETUP_BROKEN
    rijen = load_scores(decide_scores_path(review_dir))
    assert [r["skipped"] for r in rijen] == ["low_label_mass", "low_label_mass"]
    assert "MEETOPSTELLING DEUGT NIET" in capsys.readouterr().out


def test_lege_findings_map_is_geen_fout_maar_wel_zichtbaar(tmp_path: Path, capsys) -> None:
    findings_dir = tmp_path / "findings"
    findings_dir.mkdir()

    assert run(findings_dir, tmp_path / "review", backend=FakeBackend(bereikbaar=False)) == EXIT_OK

    assert "0 residual-kandidaten" in capsys.readouterr().out


def test_limit_scoort_hoogstens_n_nieuwe(mappen, capsys) -> None:
    findings_dir, review_dir = mappen
    backend = FakeBackend()

    run(findings_dir, review_dir, backend=backend, now=NU, limit=1)

    assert len(backend.prompts) == 1
    assert "1  buiten --limit" in capsys.readouterr().out


def test_cli_leest_zijn_mappen_uit_de_vlaggen(mappen, capsys) -> None:
    """Zonder server: exit 1, en de melding noemt het adres uit ``--url``."""
    findings_dir, review_dir = mappen

    rc = main([
        "decide-score", "--findings", str(findings_dir), "--review-dir", str(review_dir),
        "--url", "http://127.0.0.1:1",
    ])

    assert rc == EXIT_UNREACHABLE
    uit = capsys.readouterr().out
    assert "2 residual-kandidaten" in uit and "127.0.0.1:1" in uit
