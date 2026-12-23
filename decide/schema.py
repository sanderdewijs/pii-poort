"""
Decision schemas: the declaration that turns a question into a scoreable
prompt. See ``docs/decide-ontwerp.md`` §4.3 and §5.

A schema owns four things that must stay in lockstep: the label set, the
meaning of each label, the prompt template, and the escape value. Everything
here fails at load time rather than at call time, because a schema that is
wrong is wrong for every request and a per-request error would be noticed once
and then retried forever.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

from decide.config import decide_home

LETTERS = "ABCDEFGHIJKLMNO"
MAX_LABELS = len(LETTERS)
"""Above ~15 the letter mapping becomes its own source of error (§5)."""

VALID_KINDS = frozenset({"choice", "gate"})


class SchemaError(ValueError):
    """A schema that cannot be trusted. Raised at load, never at call."""


def render_choices(labels: list[str], betekenis: dict[str, str]) -> str:
    """The letter lines that fill ``{choices}``.

    The letter comes from the position in ``labels``; this is the only place
    that mapping is made. Writing the lines by hand in the prompt file would
    let them drift from the decoding order without anything looking wrong.
    """
    return "\n".join(f"{LETTERS[i]} = {betekenis[label]}" for i, label in enumerate(labels))


def labelset_hash(labels: list[str]) -> str:
    """Sorted, newline-joined, sha256, first twelve hex chars (§7.1).

    Sorting makes the hash blind to ordering on purpose: reordering does not
    change the *set*, so it does not change the calibration's denominator. What
    it does change is the rendered prompt, and ``prompt_hash`` catches that.
    """
    return hashlib.sha256("\n".join(sorted(labels)).encode("utf-8")).hexdigest()[:12]


def prompt_hash(template: str, labels: list[str], betekenis: dict[str, str]) -> str:
    """Over the template with ``{choices}`` filled in, ``{state}``/``{subject}`` not."""
    filled = template.replace("{choices}", render_choices(labels, betekenis))
    return hashlib.sha256(filled.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class DecisionSchema:
    id: str
    kind: str
    labels: tuple[str, ...]
    default: str
    threshold: float | None
    betekenis: dict[str, str]
    template: str
    prompt_path: Path
    true_label: str | None = None
    """For kind="gate": which label means True. Explicit beats positional."""

    @property
    def letters(self) -> tuple[str, ...]:
        return tuple(LETTERS[i] for i in range(len(self.labels)))

    @property
    def by_letter(self) -> dict[str, str]:
        return dict(zip(self.letters, self.labels, strict=True))

    @property
    def grammar(self) -> str:
        """GBNF restricting the answer position to exactly the label letters.

        This is what makes the returned distribution complete over our labels
        instead of a top-k slice of the vocabulary that may or may not contain
        them (§8.1).
        """
        return f"root ::= [{self.letters[0]}-{self.letters[-1]}]"

    @property
    def labelset_hash(self) -> str:
        return labelset_hash(list(self.labels))

    @property
    def prompt_hash(self) -> str:
        return prompt_hash(self.template, list(self.labels), self.betekenis)

    def render(self, state: str, subject: str | None = None) -> str:
        """The user message. The state goes first — it is the cached prefix (§8.3)."""
        return (
            self.template.replace("{choices}", render_choices(list(self.labels), self.betekenis))
            .replace("{state}", state)
            .replace("{subject}", subject or "")
        )


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_schema(schema_id: str, home: Path | None = None) -> DecisionSchema:
    root = home or decide_home()
    path = root / "schemas" / f"{schema_id}.toml"
    if not path.is_file():
        raise SchemaError(f"geen beslisschema op {path}")

    raw = tomllib.loads(_read(path))
    labels = list(raw.get("labels") or [])
    betekenis = dict(raw.get("betekenis") or {})
    default = raw.get("default")

    if raw.get("id") != schema_id:
        raise SchemaError(f"{path.name}: id is {raw.get('id')!r}, verwacht {schema_id!r}")
    if raw.get("kind") not in VALID_KINDS:
        raise SchemaError(f"{path.name}: kind moet een van {sorted(VALID_KINDS)} zijn")
    if not 2 <= len(labels) <= MAX_LABELS:
        raise SchemaError(f"{path.name}: {len(labels)} labels, verwacht 2 t/m {MAX_LABELS}")
    if len(set(labels)) != len(labels):
        raise SchemaError(f"{path.name}: dubbele labels")
    if not default:
        raise SchemaError(f"{path.name}: geen `default`; zonder ontsnappingswaarde krijgt "
                          "onbekende invoer met volle overtuiging een verkeerd antwoord (§3.2)")
    if default not in labels:
        raise SchemaError(f"{path.name}: `default` {default!r} staat niet in `labels`")
    met_subject = [label for label, tekst in betekenis.items() if "{subject}" in tekst]
    if met_subject:
        raise SchemaError(
            f"{path.name}: `{{subject}}` in de betekenis van {met_subject}. Het rollenblok staat "
            "in de gecachte prefix, dus het mag niet per vraag veranderen (§8.3)."
        )
    if sorted(betekenis) != sorted(labels):
        ontbreekt = sorted(set(labels) - set(betekenis))
        overtollig = sorted(set(betekenis) - set(labels))
        raise SchemaError(
            f"{path.name}: `[betekenis]` dekt niet precies `labels`. "
            f"Zonder betekenis: {ontbreekt or '-'}. Overtollig: {overtollig or '-'}."
        )

    true_label = raw.get("true_label")
    if raw["kind"] == "gate":
        if len(labels) != 2:
            raise SchemaError(f"{path.name}: een gate heeft precies twee labels")
        if true_label not in labels:
            raise SchemaError(
                f"{path.name}: een gate heeft `true_label` nodig, uit `labels` — welk label "
                "waar betekent is niets om uit de volgorde af te leiden"
            )

    prompt_path = root / str(raw.get("prompt") or "")
    if not prompt_path.is_file():
        raise SchemaError(f"{path.name}: promptsjabloon {prompt_path} bestaat niet")
    template = _read(prompt_path)

    _validate_template(template, prompt_path)

    return DecisionSchema(
        id=schema_id,
        kind=raw["kind"],
        labels=tuple(labels),
        default=default,
        threshold=raw.get("threshold"),
        betekenis=betekenis,
        template=template,
        prompt_path=prompt_path,
        true_label=true_label,
    )


def _validate_template(template: str, path: Path) -> None:
    """De state hoort vooraan; de rest is aan het schema (§8.3).

    Twee metingen van 21-09-2026 samen. Het rollenblok naar voren halen om het
    in de gecachte prefix te krijgen leverde 3% op — en kostte het model zijn
    anker: met de vraag tussen de labels en de antwoordpositie viel `F` buiten
    de top-20 en was de top gevuld met varianten van het woord "Label". Bij een
    lange state is die winst er toch al, want dan is de state zelf het grote
    deel van de prompt. Dus: state vooraan, en verder mag het schema de labels
    zetten waar het model ze het best leest.
    """
    for placeholder in ("{state}", "{choices}"):
        if placeholder not in template:
            raise SchemaError(f"{path.name}: mist `{placeholder}`")

    # `{subject}` is optioneel: een poort als "is deze invoer rommelig?" gaat
    # over de state als geheel.
    if template.index("{state}") > template.index("{choices}"):
        raise SchemaError(
            f"{path.name}: `{{state}}` moet vóór `{{choices}}` staan. De state is het deel dat "
            "bij meerdere vragen gedeeld wordt, en bij een lange state is dat vrijwel de hele "
            "prompt; staat hij achteraan, dan valt er niets te cachen (§8.3)."
        )
    handwritten = [
        line for line in template.splitlines()
        if len(line) > 2 and line[0] in LETTERS and line[1:3] == " ="
    ]
    if handwritten:
        raise SchemaError(
            f"{path.name}: handgeschreven letterregels {handwritten}. Die kunnen losraken van de "
            "volgorde in `labels` zonder dat een hash of een test dat ziet (§5)."
        )
