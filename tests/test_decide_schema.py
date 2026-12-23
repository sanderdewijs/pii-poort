"""Schemalader: alles wat mis kan zijn aan een beslisschema faalt bij het laden.

Dat is geen stijlkeuze. Een schema dat fout is, is fout voor elk request; een
fout die pas bij de aanroep opduikt wordt één keer opgemerkt en daarna eindeloos
opnieuw geprobeerd. Zie docs/decide-ontwerp.md §5.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from decide.schema import (
    DecisionSchema,
    SchemaError,
    labelset_hash,
    load_schema,
    prompt_hash,
    render_choices,
)

GOED_SJABLOON = "{state}\n\nVraag over {subject}?\n\n{choices}\n\nLabel:\n"
"""§8.3: de state vooraan; de labels staan waar het model ze het best leest."""

BASIS = {
    "id": "t.rol.v1",
    "kind": "choice",
    "labels": ["EEN", "TWEE", "GEEN"],
    "default": "GEEN",
    "prompt": "schemas/t.rol.v1.prompt.md",
    "betekenis": {"EEN": "de eerste", "TWEE": "de tweede", "GEEN": "geen van beide"},
}


def _schrijf(home: Path, schema: dict, sjabloon: str = GOED_SJABLOON) -> Path:
    (home / "schemas").mkdir(parents=True, exist_ok=True)
    regels = []
    for sleutel, waarde in schema.items():
        if sleutel == "betekenis":
            continue
        regels.append(f"{sleutel} = {waarde!r}".replace("'", '"'))
    if "betekenis" in schema:
        regels.append("\n[betekenis]")
        regels += [f'{k} = "{v}"' for k, v in schema["betekenis"].items()]
    (home / "schemas" / f"{schema['id']}.toml").write_text("\n".join(regels), encoding="utf-8")
    (home / schema["prompt"]).write_text(sjabloon, encoding="utf-8")
    return home


def test_laadt_een_geldig_schema(tmp_path: Path) -> None:
    schema = load_schema("t.rol.v1", home=_schrijf(tmp_path, BASIS))

    assert isinstance(schema, DecisionSchema)
    assert schema.labels == ("EEN", "TWEE", "GEEN")
    assert schema.letters == ("A", "B", "C")
    assert schema.by_letter == {"A": "EEN", "B": "TWEE", "C": "GEEN"}
    assert schema.grammar == "root ::= [A-C]"


def test_rendert_de_state_vooraan_en_letters_uit_labels(tmp_path: Path) -> None:
    schema = load_schema("t.rol.v1", home=_schrijf(tmp_path, BASIS))
    gerenderd = schema.render("De tekst.", "Jan")

    assert gerenderd.index("De tekst.") < gerenderd.index("A = de eerste")
    assert "B = de tweede" in gerenderd
    assert "Vraag over Jan?" in gerenderd
    assert "{" not in gerenderd


def test_accepteert_een_sjabloon_zonder_subject(tmp_path: Path) -> None:
    """Een poort gaat over de state als geheel en heeft geen subject."""
    sjabloon = "{state}\n\nRommelig?\n\n{choices}\n\nLabel:\n"

    schema = load_schema("t.rol.v1", home=_schrijf(tmp_path, BASIS, sjabloon))

    assert "{" not in schema.render("de tekst")


def test_weigert_subject_in_een_betekenis(tmp_path: Path) -> None:
    """Het rollenblok zit in de gecachte prefix; verandert het per vraag, dan
    valt de winst van §8.3 weg zonder dat iets fout oogt."""
    kapot = {**BASIS, "betekenis": {"EEN": "de eerste", "TWEE": "de tweede",
                                    "GEEN": "onduidelijk, of {subject} is geen persoon"}}

    with pytest.raises(SchemaError, match=r"`\{subject\}` in de betekenis"):
        load_schema("t.rol.v1", home=_schrijf(tmp_path, kapot))


@pytest.mark.parametrize(
    ("aanpassing", "brokstuk"),
    [
        ({"default": "BESTAATNIET"}, "staat niet in `labels`"),
        ({"default": ""}, "geen `default`"),
        ({"kind": "orakel"}, "kind moet"),
        ({"labels": ["EEN"]}, "verwacht 2 t/m"),
        ({"labels": ["EEN", "EEN", "GEEN"]}, "dubbele labels"),
        ({"betekenis": {"EEN": "x", "GEEN": "y"}}, "dekt niet precies"),
    ],
)
def test_weigert_een_onbetrouwbaar_schema(tmp_path: Path, aanpassing: dict, brokstuk: str) -> None:
    with pytest.raises(SchemaError, match=brokstuk):
        load_schema("t.rol.v1", home=_schrijf(tmp_path, {**BASIS, **aanpassing}))


def test_weigert_handgeschreven_letterregels(tmp_path: Path) -> None:
    """§5: staan de letters óók met de hand in de prompt, dan kan die tekst
    losraken van de volgorde in `labels` zonder dat iets fout oogt."""
    sjabloon = "{state}\n\n{choices}\n\nA = de eerste\nB = de tweede\n\nLabel:\n"

    with pytest.raises(SchemaError, match="handgeschreven letterregels"):
        load_schema("t.rol.v1", home=_schrijf(tmp_path, BASIS, sjabloon))


def test_weigert_een_state_die_niet_vooraan_staat(tmp_path: Path) -> None:
    """Bij een lange state is dat vrijwel de hele prompt; staat hij achteraan,
    dan valt er niets te cachen."""
    sjabloon = "{choices}\n\n{state}\n\nVraag over {subject}?\nLabel:\n"

    with pytest.raises(SchemaError, match="moet vóór"):
        load_schema("t.rol.v1", home=_schrijf(tmp_path, BASIS, sjabloon))


def test_gate_heeft_een_expliciet_true_label(tmp_path: Path) -> None:
    gate = {**BASIS, "kind": "gate", "labels": ["JA", "NEE"], "default": "NEE",
            "betekenis": {"JA": "wel", "NEE": "niet"}}

    with pytest.raises(SchemaError, match="`true_label` nodig"):
        load_schema("t.rol.v1", home=_schrijf(tmp_path, gate))

    schema = load_schema("t.rol.v1", home=_schrijf(tmp_path, {**gate, "true_label": "JA"}))
    assert schema.true_label == "JA"


class TestHashes:
    """§7.1: samen dekken de twee hashes precies wat er kan schuiven."""

    def test_labelset_hash_negeert_volgorde(self) -> None:
        assert labelset_hash(["A", "B", "C"]) == labelset_hash(["C", "A", "B"])

    def test_labelset_hash_ziet_een_label_erbij(self) -> None:
        assert labelset_hash(["A", "B"]) != labelset_hash(["A", "B", "C"])

    def test_prompt_hash_ziet_wel_een_herordening(self) -> None:
        """Precies het gat dat labelset_hash openlaat: dezelfde verzameling,
        andere letter-naar-labelmapping."""
        betekenis = {"EEN": "de eerste", "TWEE": "de tweede"}
        origineel = prompt_hash(GOED_SJABLOON, ["EEN", "TWEE"], betekenis)
        omgedraaid = prompt_hash(GOED_SJABLOON, ["TWEE", "EEN"], betekenis)

        assert labelset_hash(["EEN", "TWEE"]) == labelset_hash(["TWEE", "EEN"])
        assert origineel != omgedraaid

    def test_render_choices_koppelt_letter_aan_positie(self) -> None:
        blok = render_choices(["EEN", "TWEE"], {"EEN": "de eerste", "TWEE": "de tweede"})
        assert blok == "A = de eerste\nB = de tweede"


def test_het_echte_rolschema_laadt(tmp_path: Path) -> None:
    """Rookt het schema dat in de repo staat, met zijn eigen promptbestand."""
    schema = load_schema("pii.rol.v1")

    assert schema.labels[-1] == schema.default == "GEEN"
    assert schema.letters == ("A", "B", "C", "D", "E", "F")
    assert schema.grammar == "root ::= [A-F]"
    assert "CLIENT" in schema.labels
