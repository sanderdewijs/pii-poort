"""
The public call: one state, several questions, one round trip per question
against a shared prefix. See ``docs/decide-ontwerp.md`` §4.

What this does not do is as important as what it does. It never generates text,
never extracts a span, never reasons across steps, and never suppresses
anything a caller already knows. It picks from a set the caller declared, and
says how the mass was divided.
"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from decide.backend import BackendError, LlamaCppBackend
from decide.config import decide_home, decide_model, decide_quant
from decide.schema import DecisionSchema, load_schema

SKIP_REASONS = frozenset(
    {"timeout", "unreachable", "incomplete_labels", "low_label_mass", "bad_response_shape"}
)
"""Closed set (§4.1). A missing calibration is NOT a skip — see `Answer`."""


@dataclass(frozen=True)
class Choice:
    id: str
    schema: str
    subject: str | None = None


@dataclass(frozen=True)
class Gate:
    id: str
    schema: str
    subject: str | None = None


@dataclass
class Answer:
    kind: str
    value: object
    calibrated: bool
    p: float | None = None
    rank: list[str] | None = None
    runner_up: str | None = None
    margin: float | None = None
    skipped: str | None = None


@dataclass
class DecideResult:
    answers: dict[str, Answer]
    report: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "answers": {k: {kk: vv for kk, vv in asdict(v).items() if vv is not None}
                        for k, v in self.answers.items()},
            "report": self.report,
        }


class CalibrationMismatch(RuntimeError):
    """A calibration exists for this key but nothing is applying it.

    Refusing here is deliberate. Silently running uncalibrated while a fitted
    file sits on disk is the failure mode this whole design is built to avoid:
    the output looks the same either way.
    """


def calibration_key(schema: DecisionSchema, model: str, quant: str) -> str:
    return f"{schema.id}__{model}__{quant.lower()}__{schema.labelset_hash}"


def calibration_path(schema: DecisionSchema, model: str, quant: str, home: Path) -> Path:
    return home / "calibration" / f"{calibration_key(schema, model, quant)}.toml"


def decide(
    state: str,
    questions: list[Choice | Gate],
    *,
    backend: LlamaCppBackend | None = None,
    calibrator: object | None = None,
    home: Path | None = None,
) -> DecideResult:
    root = home or decide_home()
    model, quant = decide_model(), decide_quant()
    runner = backend or LlamaCppBackend()

    answers: dict[str, Answer] = {}
    raw_by_question: dict[str, dict[str, float]] = {}
    skipped: list[str] = []
    keys: list[str] = []
    prompt_tokens = 0
    cache_hits: list[bool] = []
    label_masses: list[float] = []
    total_ms = 0.0

    for question in questions:
        schema = load_schema(question.schema, home=root)
        _guard_calibration(schema, model, quant, root, calibrator)
        keys.append(calibration_key(schema, model, quant))

        try:
            prompt = runner.apply_template(schema.render(state, question.subject))
            result = runner.score(prompt, schema.letters, schema.grammar)
        except BackendError as exc:
            answers[question.id] = Answer(
                kind=_kind(question), value=schema.default, calibrated=False, skipped=exc.reason
            )
            skipped.append(question.id)
            continue

        raw = {schema.by_letter[letter]: p for letter, p in result.probs.items()}
        raw_by_question[question.id] = raw
        answers[question.id] = _answer(question, schema, raw)

        total_ms += result.ms
        label_masses.append(result.label_mass)
        prompt_tokens += result.prompt_tokens or 0
        if result.prefix_cache_hit is not None:
            cache_hits.append(result.prefix_cache_hit)

    return DecideResult(
        answers=answers,
        report={
            "model": model,
            "quantisatie": quant,
            "calibration_key": keys[0] if len(set(keys)) == 1 else keys,
            "prompt_tokens": prompt_tokens or None,
            "prefix_cache_hit": all(cache_hits) if cache_hits else None,
            "ms": round(total_ms, 1),
            "label_mass": round(min(label_masses), 4) if label_masses else None,
            "skipped": skipped,
            "raw": raw_by_question,
        },
    )


def _kind(question: Choice | Gate) -> str:
    return "gate" if isinstance(question, Gate) else "choice"


def _answer(question: Choice | Gate, schema: DecisionSchema, raw: dict[str, float]) -> Answer:
    """Uncalibrated for now: a ranking, never a probability (§3.3, §6.4).

    `p` stays absent until a calibrator maps the raw value onto a frequency.
    Handing out the softmax value as a confidence is the single easiest way to
    make this system look trustworthy while it is not.
    """
    ordered = sorted(raw, key=lambda label: raw[label], reverse=True)
    winner, runner_up = ordered[0], (ordered[1] if len(ordered) > 1 else None)

    if isinstance(question, Gate):
        return Answer(
            kind="gate",
            value=winner == _true_label(schema),
            calibrated=False,
            rank=ordered,
        )

    return Answer(
        kind="choice",
        value=winner,
        calibrated=False,
        rank=ordered,
        runner_up=runner_up,
        margin=round(raw[winner] - raw[runner_up], 6) if runner_up else None,
    )


def _true_label(schema: DecisionSchema) -> str:
    return schema.true_label or schema.labels[0]


def _guard_calibration(
    schema: DecisionSchema, model: str, quant: str, home: Path, calibrator: object | None
) -> None:
    if calibrator is not None:
        return
    path = calibration_path(schema, model, quant, home)
    if path.is_file():
        raise CalibrationMismatch(
            f"{path.name} bestaat, maar decide() kreeg geen calibrator mee. Ongekalibreerd "
            "doordraaien terwijl er een gefit bestand ligt levert antwoorden op die er precies "
            "hetzelfde uitzien als gekalibreerde — geef de calibrator mee, of haal het bestand weg."
        )


def load_calibration(path: Path) -> dict:
    """Read a calibration file. Applying it is step 5; this only reads."""
    return tomllib.loads(path.read_text(encoding="utf-8"))
