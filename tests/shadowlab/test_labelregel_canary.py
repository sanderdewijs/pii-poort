"""Het canary-sjabloon voor namen achter een labelregel (sjabloonset v6).

Zonder dit sjabloon meet de nachtelijke recall het gat uit
``docs/labelregel-namen-ontwerp.md`` niet, en is de labelherscan in de trend
onzichtbaar (ontwerp §7).
"""

from __future__ import annotations

import random

from shadowlab.canary.templates import (
    EXPECT_GONE,
    EXPECT_SURVIVES,
    TEMPLATE_SET_VERSION,
    TEMPLATES_BY_ID,
    render,
)
from shadowlab.canary.values import ZORGREGELS

ID = "embedded_labelregel_verificatie"


def test_de_set_is_opgehoogd() -> None:
    """Zonder ophoging is een recallbreuk niet van een regressie te scheiden."""
    assert TEMPLATE_SET_VERSION >= 6
    assert ID in TEMPLATES_BY_ID


def test_naam_staat_achter_het_label_en_de_regel_eindigt_erna() -> None:
    """De vorm van het productielek: label, naam, regeleinde, medische regel."""
    for seed in range(40):
        rendered = render(TEMPLATES_BY_ID[ID], random.Random(seed))
        injection, zorgregel = rendered.injections
        assert injection.type == "PERSON"
        line_start = rendered.text.rfind("\n", 0, injection.start) + 1
        line_end = rendered.text.index("\n", injection.start)
        label = rendered.text[line_start : injection.start]
        assert label.split(":")[0] in {"Verificatie door", "Uitgevoerd door", "Behandelaar"}
        assert line_end == injection.start + len(injection.surface), "naam loopt niet tot regeleinde"
        assert zorgregel.start == line_end + 1, "zorgregel staat niet direct onder de naam"


def test_titel_is_context_geen_injectie() -> None:
    """``mw.`` en ``dr.`` zijn geen persoonsgegeven en tellen niet in de recall."""
    seen = set()
    for seed in range(80):
        rendered = render(TEMPLATES_BY_ID[ID], random.Random(seed))
        injection = rendered.injections[0]
        line_start = rendered.text.rfind("\n", 0, injection.start) + 1
        seen.add(rendered.text[line_start : injection.start].split(": ", 1)[1])
        assert not injection.surface.startswith(("mw.", "dr."))
    assert seen == {"", "mw. ", "dr. "}


def test_zorgregel_moet_blijven_en_telt_niet_in_de_recall() -> None:
    """De medische regel is geen persoonsgegeven: ``blijft``, niet ``weg``."""
    for seed in range(40):
        rendered = render(TEMPLATES_BY_ID[ID], random.Random(seed))
        person, zorgregel = rendered.injections
        assert person.expect == EXPECT_GONE
        assert zorgregel.type == "ZORGREGEL"
        assert zorgregel.expect == EXPECT_SURVIVES
        assert zorgregel.surface in ZORGREGELS
