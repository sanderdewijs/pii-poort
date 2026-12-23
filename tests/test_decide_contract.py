"""Bewaakt de afspraken rond de decide()-laag zolang er nog geen decide() is.

Aanleiding: `docs/decide-ontwerp.md` legt drie dingen vast die stil kunnen gaan
schuiven. De rolwoordenlijst staat in twee ontwerpdocumenten en straks ook in een
schemabestand. De laagvolgorde staat in twee documenten en in
`app/pseudonymizer.py`. En een kalibratie hoort bij precies één labelset: wie er
een rol bij zet zonder te hercalibreren houdt drempels over die op een andere
noemer zijn gefit, en dat is een stille fout — het systeem blijft antwoorden
geven die er net zo uitzien als daarvoor.

Deze tests draaien nu al voor wat er nu al bestaat (document tegen document) en
slaan de rest netjes over totdat het artefact er is. Zodra iemand
`LAYER_ANNOTATION`, een schemabestand of een kalibratiebestand toevoegt, bijten
ze vanzelf. Dat het diagram in §3 van het annotatielaagdocument klopt blijft
mensenwerk.

De pakketmap is instelbaar via ``DECIDE_HOME``, omdat `decide` een eigen repo
krijgt (`docs/decide-ontwerp.md`, kop). Standaard is dat deze repo, zodat de
tests blijven werken zolang alles nog hier staat.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

import pytest

from decide.schema import labelset_hash, prompt_hash, render_choices

REPO_ROOT = Path(__file__).resolve().parent.parent
ANNOTATIELAAG = REPO_ROOT / "docs" / "annotatielaag-en-rag-keten.md"
DECIDE = REPO_ROOT / "docs" / "decide-ontwerp.md"

DECIDE_HOME = Path(os.environ.get("DECIDE_HOME", str(REPO_ROOT)))
SCHEMA_DIR = DECIDE_HOME / "schemas"
CALIBRATION_DIR = DECIDE_HOME / "calibration"

ROL_SCHEMA_ID = "pii.rol.v1"


# --------------------------------------------------------------------------
# Parsers — bewust tekstueel. De bron is wat een lezer in het document ziet,
# niet een structuur die we er zelf naast leggen.
# --------------------------------------------------------------------------

def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rollen_uit_annotatielaag() -> list[str]:
    """De gesloten rolwoordenlijst uit §4.4, zonder de terugvalwaarde PERSON."""
    tekst = " ".join(_read(ANNOTATIELAAG).split())
    match = re.search(r"(?:Voorstel voor v1|Vastgesteld [\d-]+):(.+?)Alles daarbuiten", tekst)
    assert match is not None, (
        "geen rolwoordenlijst gevonden in docs/annotatielaag-en-rag-keten.md §4.4; verwacht "
        "'Vastgesteld <datum>: ... Alles daarbuiten' (of nog 'Voorstel voor v1: ...')"
    )
    return re.findall(r"`([A-Z][A-Z_]*)`", match.group(1))


def _toml_blokken(markdown: str) -> list[dict]:
    out = []
    for blok in re.findall(r"```toml\n(.*?)```", markdown, re.DOTALL):
        try:
            out.append(tomllib.loads(blok))
        except tomllib.TOMLDecodeError as exc:  # pragma: no cover - diagnostiek
            raise AssertionError(f"onparseerbaar TOML-blok in het ontwerp: {exc}") from exc
    return out


def rolschema_uit_decide_doc() -> dict:
    """Het voorbeeldschema voor `pii.rol.v1` uit §4.3."""
    for blok in _toml_blokken(_read(DECIDE)):
        if blok.get("id") == ROL_SCHEMA_ID:
            return blok
    raise AssertionError(
        f"geen TOML-blok met id = {ROL_SCHEMA_ID!r} in docs/decide-ontwerp.md §4.3"
    )


def gedocumenteerde_laagvolgorde(pad: Path, patroon: re.Pattern[str]) -> dict[str, int]:
    return {laag: int(prio) for prio, laag in patroon.findall(_read(pad))}


_TABELRIJ = re.compile(r"^\|\s*(\d+)\s*\|\s*`([a-z]+)`\s*\|", re.MULTILINE)
"""Rijen uit de prioriteitstabel in annotatielaag §4.3: | 0 | `manifest` | … |"""

_INLINE_VOLGORDE = re.compile(r"\{([a-z]+: \d+(?:, [a-z]+: \d+)+)\}")
"""De inline-notatie in decide-ontwerp §9.3: {manifest: 0, regex: 1, …}"""


GOUDEN_LABELSET_HASH = "166bf4228ae7"
GOUDEN_PROMPT_HASH = "08a173ee1003"
"""Vaste vectoren over de implementatie in ``decide/schema.py``.

Die implementatie is de bron — kalibratiebestanden worden ermee geschreven, dus
een tweede kopie hier zou precies het soort stille afwijking opleveren dat deze
tests moeten vangen. Wat de test wél doet is de definitie vastpinnen: verandert
iemand de hash (andere sortering, ander aantal tekens, andere invulling van
``{choices}``), dan vallen deze twee getallen om en is elke bestaande
kalibratie ongeldig geworden zonder dat iemand dat bedoelde.
"""


# --------------------------------------------------------------------------
# Wat nu al te controleren is: document tegen document.
# --------------------------------------------------------------------------

def test_beide_ontwerpen_noemen_dezelfde_rollen() -> None:
    uit_annotatielaag = rollen_uit_annotatielaag()
    schema = rolschema_uit_decide_doc()
    uit_decide = [label for label in schema["labels"] if label != schema["default"]]

    assert uit_annotatielaag, "lege rolwoordenlijst geparsed uit het annotatielaagdocument"
    assert sorted(uit_decide) == sorted(uit_annotatielaag), (
        "docs/decide-ontwerp.md §4.3 en docs/annotatielaag-en-rag-keten.md §4.4 lopen uiteen. "
        f"Alleen in decide: {sorted(set(uit_decide) - set(uit_annotatielaag)) or '-'}. "
        f"Alleen in annotatielaag: {sorted(set(uit_annotatielaag) - set(uit_decide)) or '-'}."
    )


def test_rolschema_heeft_een_ontsnappingswaarde() -> None:
    """§3.2: zonder ontsnappingswaarde krijgt onbekende invoer met volle
    overtuiging een verkeerd antwoord, want de softmax verdeelt altijd 1,0."""
    schema = rolschema_uit_decide_doc()

    assert "default" in schema, f"{ROL_SCHEMA_ID} heeft geen `default`"
    assert schema["default"] in schema["labels"], (
        f"`default` = {schema['default']!r} staat niet in `labels` van {ROL_SCHEMA_ID}"
    )
    assert schema["default"] not in rollen_uit_annotatielaag(), (
        "de ontsnappingswaarde mag geen echte rol zijn — anders is 'geen rol' "
        "niet te onderscheiden van een toegekende rol"
    )


def test_laagvolgorde_is_in_beide_documenten_gelijk() -> None:
    uit_tabel = gedocumenteerde_laagvolgorde(ANNOTATIELAAG, _TABELRIJ)

    match = _INLINE_VOLGORDE.search(_read(DECIDE))
    assert match is not None, "geen laagvolgorde-notatie gevonden in docs/decide-ontwerp.md §9.3"
    uit_decide = {
        laag.strip(): int(prio)
        for laag, prio in (deel.split(":") for deel in match.group(1).split(", "))
    }

    assert uit_tabel == uit_decide, (
        "docs/annotatielaag-en-rag-keten.md §4.3 en docs/decide-ontwerp.md §9.3 "
        f"beschrijven een andere laagvolgorde: {uit_tabel} tegen {uit_decide}."
    )


# --------------------------------------------------------------------------
# Wat bijt zodra het artefact er is.
# --------------------------------------------------------------------------

def test_code_volgt_de_gedocumenteerde_laagvolgorde() -> None:
    from app import pseudonymizer

    if not hasattr(pseudonymizer, "LAYER_ANNOTATION"):
        pytest.skip("annotatielaag nog niet gebouwd; geen LAYER_ANNOTATION in app/pseudonymizer.py")

    assert gedocumenteerde_laagvolgorde(ANNOTATIELAAG,
        _TABELRIJ) == pseudonymizer._LAYER_PRIORITY, (
        "_LAYER_PRIORITY loopt uit de pas met docs/annotatielaag-en-rag-keten.md §4.3"
    )


def test_veldnaam_voor_modelgokken_staat_los_van_known_entities() -> None:
    """§4.3 van het annotatielaagdocument: een gok hoort niet in `known_entities`,
    want dat veld betekent 'de beller wéét het' en draagt manifestprioriteit."""
    from app import schemas

    if not hasattr(schemas, "InferredEntity"):
        pytest.skip("annotatielaag nog niet gebouwd; geen InferredEntity in app/schemas.py")

    velden = schemas.PseudonymizeRequest.model_fields
    assert "inferred_entities" in velden, (
        "docs/annotatielaag-en-rag-keten.md §4.3 schrijft het veld `inferred_entities` voor"
    )
    assert "role" in schemas.InferredEntity.model_fields, (
        "InferredEntity hoort een `role` te dragen — dat is wat decide() invult"
    )


def _schemabestanden() -> list[Path]:
    if not SCHEMA_DIR.is_dir():
        return []
    return sorted(SCHEMA_DIR.glob("*.toml"))


def test_elk_schemabestand_heeft_een_geldige_ontsnappingswaarde() -> None:
    bestanden = _schemabestanden()
    if not bestanden:
        pytest.skip(f"nog geen beslisschema's in {SCHEMA_DIR}")

    for pad in bestanden:
        schema = tomllib.loads(_read(pad))
        assert schema.get("default"), f"{pad.name}: geen `default` (§3.2)"
        assert schema["default"] in schema.get("labels", []), (
            f"{pad.name}: `default` = {schema['default']!r} staat niet in `labels`"
        )


def test_rolschemabestand_volgt_het_ontwerp() -> None:
    pad = SCHEMA_DIR / f"{ROL_SCHEMA_ID}.toml"
    if not pad.is_file():
        pytest.skip(f"{pad} bestaat nog niet")

    uit_bestand = sorted(tomllib.loads(_read(pad))["labels"])
    uit_ontwerp = sorted(rolschema_uit_decide_doc()["labels"])

    assert uit_bestand == uit_ontwerp, (
        f"{pad.name} loopt uit de pas met docs/decide-ontwerp.md §4.3"
    )


def test_kalibraties_horen_bij_de_actuele_labelset() -> None:
    """§7: model, quantisatie, labelset en prompt zitten alle vier in de sleutel.

    Deze test dekt de labelset, omdat die het vaakst verandert en het stilst
    faalt: één rol erbij en de softmax verdeelt over een andere noemer, terwijl
    elke gefitte drempel blijft staan alsof er niets gebeurd is.
    """
    if not CALIBRATION_DIR.is_dir():
        pytest.skip(f"nog geen kalibraties in {CALIBRATION_DIR}")

    bestanden = sorted(CALIBRATION_DIR.glob("*.toml"))
    if not bestanden:
        pytest.skip(f"nog geen kalibraties in {CALIBRATION_DIR}")

    for pad in bestanden:
        kalibratie = tomllib.loads(_read(pad))
        schema_pad = SCHEMA_DIR / f"{kalibratie['schema']}.toml"
        assert schema_pad.is_file(), (
            f"{pad.name} verwijst naar schema {kalibratie['schema']!r} dat niet bestaat"
        )

        verwacht = labelset_hash(tomllib.loads(_read(schema_pad))["labels"])
        assert kalibratie["labelset_hash"] == verwacht, (
            f"{pad.name} is gefit op een andere labelset dan {schema_pad.name} nu bevat "
            f"({kalibratie['labelset_hash']} tegen {verwacht}). Hercalibreren, of de "
            "labelwijziging terugdraaien — de drempels in dit bestand gelden niet meer."
        )


def test_elk_label_heeft_een_betekenis_in_het_ontwerp() -> None:
    """§5, vierde harde eis: zonder betekenis krijgt een label een letter die
    het model niet kan plaatsen."""
    schema = rolschema_uit_decide_doc()
    betekenis = schema.get("betekenis", {})

    assert sorted(betekenis) == sorted(schema["labels"]), (
        "docs/decide-ontwerp.md §4.3: `[betekenis]` dekt niet precies `labels`. "
        f"Zonder betekenis: {sorted(set(schema['labels']) - set(betekenis)) or '-'}. "
        f"Overtollig: {sorted(set(betekenis) - set(schema['labels'])) or '-'}."
    )


def test_promptsjabloon_schrijft_de_letters_niet_zelf_op() -> None:
    schema_pad = SCHEMA_DIR / f"{ROL_SCHEMA_ID}.toml"
    if not schema_pad.is_file():
        pytest.skip(f"{schema_pad} bestaat nog niet")

    sjabloon_pad = DECIDE_HOME / tomllib.loads(_read(schema_pad))["prompt"]
    assert sjabloon_pad.is_file(), (
        f"{schema_pad.name} verwijst naar {sjabloon_pad}, dat niet bestaat"
    )
    sjabloon = _read(sjabloon_pad)

    assert "{choices}" in sjabloon, (
        f"{sjabloon_pad.name} mist `{{choices}}`; de letterregels horen gegenereerd te worden (§5)"
    )
    handmatig = re.findall(r"^[A-Z] = ", sjabloon, re.MULTILINE)
    assert not handmatig, (
        f"{sjabloon_pad.name} bevat handgeschreven letterregels ({handmatig}). Die kunnen losraken "
        "van de volgorde in `labels` zonder dat een hash of een test dat ziet — precies de stille "
        "fout die §5 uitsluit."
    )


def test_kalibraties_horen_bij_het_actuele_promptsjabloon() -> None:
    """De tweede helft van de sleutel uit §7.1. `labelset_hash` ziet een
    herordening niet — die sorteert bewust — dus dit is de enige test die
    hem vangt."""
    if not CALIBRATION_DIR.is_dir():
        pytest.skip(f"nog geen kalibraties in {CALIBRATION_DIR}")

    bestanden = [
        (pad, tomllib.loads(_read(pad)))
        for pad in sorted(CALIBRATION_DIR.glob("*.toml"))
    ]
    met_prompthash = [(pad, k) for pad, k in bestanden if "prompt_hash" in k]
    if not met_prompthash:
        pytest.skip("nog geen kalibratie met een prompt_hash")

    for pad, kalibratie in met_prompthash:
        schema = tomllib.loads(_read(SCHEMA_DIR / f"{kalibratie['schema']}.toml"))
        verwacht = prompt_hash(
            _read(DECIDE_HOME / schema["prompt"]), schema["labels"], schema["betekenis"]
        )
        assert kalibratie["prompt_hash"] == verwacht, (
            f"{pad.name} is gefit op een ander promptsjabloon of een andere labelvolgorde "
            f"({kalibratie['prompt_hash']} tegen {verwacht}). Hercalibreren."
        )


def test_de_hashdefinitie_ligt_vast() -> None:
    """Verandert de definitie, dan is elke bestaande kalibratie stil ongeldig."""
    assert labelset_hash(["CLIENT", "WEDERPARTIJ", "GEEN"]) == GOUDEN_LABELSET_HASH
    assert prompt_hash(
        "{state}\n\n{choices}\n\nLabel:\n",
        ["EEN", "TWEE"],
        {"EEN": "de eerste", "TWEE": "de tweede"},
    ) == GOUDEN_PROMPT_HASH
    assert render_choices(["EEN", "TWEE"], {"EEN": "de eerste", "TWEE": "de tweede"}) == (
        "A = de eerste\nB = de tweede"
    )
