"""Over-redactie over de regelgrens: een naamspan die de regel eronder meeneemt.

Meetaanleiding
--------------
Op het canary-sjabloon ``embedded_labelregel_verificatie`` (set v6) verdween
de medische regel onder de naam in 280 van 300 trekkingen achter het
naamtoken: 231 keer via ``name_extend`` (``Kunstmatige`` erbij), 49 keer via
een spaCy-span over de regelgrens. Dat sloopt precies de informatie waarvoor
de tekst wordt verwerkt. Ontwerp: ``docs/regelgrens-overredactie-ontwerp.md``.

Wat deze tests vastleggen
-------------------------
* De gaten, gedicht door ``app/line_trim.py`` op 03-12-2026 (tot dan
  ``xfail(strict=True)``): de regel onder een labelregel blijft staan, voor
  gewone namen, namen met titel, en een LOCATION-span.
* De remmen (slagen nu, moeten blijven slagen): een over regels afgebroken
  naam blijft één span, in lopende tekst en achter een label; een label
  buiten de gesloten lijst verandert niets; geen enkel canary-sjabloon gaat
  meer lekken.

De namen zijn verzonnen. ``Ravensbergen`` en ``Roelvink`` komen uit de
canary-generator en reproduceren met ``nl_core_news_lg`` 3.7.0 een
LOCATION-span en een span die midden in de naam begint.
"""

from __future__ import annotations

import random
import re

import pytest

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402
from shadowlab.canary.templates import TEMPLATES, TEMPLATES_BY_ID, render  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


MEDISCH = "Kunstmatige beademing ja"


def spans(analyzer, text: str) -> list[tuple[int, int, str]]:
    return [
        (c.start, c.end, c.entity_type)
        for c in select_spans(text, analyze_text(analyzer, text, None), [])
    ]


def masked(analyzer, text: str, part: str) -> list[str]:
    """Geredigeerde stukken die ``part`` raken."""
    start = text.index(part)
    end = start + len(part)
    return [text[s:e] for s, e, _ in spans(analyzer, text) if s < end and e > start]


def exposed(analyzer, text: str, name: str) -> list[str]:
    """Hoofdletterwoorden van ``name`` die buiten elke span vallen."""
    start = text.index(name)
    ranges = spans(analyzer, text)
    out = []
    for m in re.finditer(r"\S+", name):
        ws, we = start + m.start(), start + m.end()
        if m.group(0).islower():
            continue
        if not any(s <= ws and we <= e for s, e, _ in ranges):
            out.append(m.group(0))
    return out


def record(line: str) -> str:
    return f"Reanimatie ja\n{line}\n{MEDISCH}\nOpname op intensive care nee\n"


# ------------------------------------------------------------------- gaten


@pytest.mark.parametrize(
    "line",
    [
        "Verificatie door: Anna Zwiersen",
        "Behandelaar: Mees Jansen",
        "Uitgevoerd door: mw. Femke de Boer",
        "Verificatie door: dr. Zalka Hoekstra",
        "Behandelaar: dr. Ravensbergen",
        "Verificatie door: mw. Ilse Roelvink",
    ],
)
def test_regel_onder_een_labelregel_blijft_staan(analyzer, line: str) -> None:
    text = record(line)
    assert masked(analyzer, text, MEDISCH) == []


def test_canary_sjabloon_geen_span_over_de_regelgrens(analyzer) -> None:
    """De meting uit het ontwerp §1, op 100 trekkingen in plaats van 300.

    Getoetst wordt wat de knip belooft: geen span die op de labelregel begint
    en in de zorgregel eronder doorloopt. Een span die pás op de zorgregel
    begint (spaCy: ``LOCATION 'Behandelbeperking'``, 5/100) valt buiten de knip
    (ontwerp §6); die meet de canary zelf, via ``expect=blijft``.
    """
    template = TEMPLATES_BY_ID["embedded_labelregel_verificatie"]
    over_de_grens = 0
    for seed in range(100):
        rendered = render(template, random.Random(seed))
        [zorgregel] = [i for i in rendered.injections if i.type == "ZORGREGEL"]
        if any(
            s < zorgregel.start < e
            for s, e, _ in spans(analyzer, rendered.text)
        ):
            over_de_grens += 1
    assert over_de_grens == 0, f"span over de regelgrens in {over_de_grens}/100"


def test_afgebroken_naam_achter_label_neemt_derde_regel_niet_mee(analyzer) -> None:
    """``Femke\\nZwiersen`` is één naam; de regel daarna hoort er niet bij."""
    text = f"Verificatie door: Femke\nZwiersen\n{MEDISCH}\n"
    assert masked(analyzer, text, MEDISCH) == []


# ------------------------------------------------------------------- remmen


@pytest.mark.parametrize(
    "text, name",
    [
        ("Notitie: contact met de bewindvoerder van Femke\nZwiersen over de regeling.", "Femke\nZwiersen"),
        ("Verificatie door: Femke\nZwiersen\nKunstmatige beademing ja\n", "Femke\nZwiersen"),
        ("Betreft: Femke\nZwiersen, geb. 14-03-1968\n", "Femke\nZwiersen"),
    ],
)
def test_afgebroken_naam_blijft_een_naam(analyzer, text: str, name: str) -> None:
    """De reden dat ``name_extend`` een regeleinde mag oversteken (``Femke\\nZwiersen``)."""
    assert exposed(analyzer, text, name) == []


def test_label_buiten_de_lijst_verandert_niets(analyzer) -> None:
    """De knip geldt alleen voor de gesloten lijst uit ``label_rescan``.

    ``Besproken met:`` staat er niet in; wat daar nu gebeurt, blijft gebeuren.
    Deze test legt de huidige uitkomst vast in plaats van hem goed te keuren.
    """
    text = record("Besproken met: Anna Zwiersen")
    assert exposed(analyzer, text, "Anna Zwiersen") == []


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_geen_canary_sjabloon_gaat_meer_lekken(analyzer, template) -> None:
    """Een knip redigeert minder; hij mag daarbij geen injectie blootleggen.

    Op 03-12-2026 lekte zonder knip een vast aantal injecties per sjabloon
    (vooral de bewust moeilijke rommel- en mangled-sjablonen). Het prototype
    veranderde dat aantal in geen enkel sjabloon. Deze test vergelijkt niet
    met een vastgelegd getal maar met de redactor zonder knip, zodat hij niet
    meebeweegt met verbeteringen elders.
    """
    import os

    def lekken(env: str) -> int:
        old = os.environ.get("PII_LINE_TRIM_ENABLED")
        os.environ["PII_LINE_TRIM_ENABLED"] = env
        try:
            n = 0
            for seed in range(20):
                r = render(template, random.Random(seed))
                ranges = spans(analyzer, r.text)
                for inj in r.injections:
                    if inj.expect != "weg":
                        continue
                    for m in re.finditer(r"\S+", inj.surface):
                        ws, we = inj.start + m.start(), inj.start + m.end()
                        if not m.group(0).islower() and not any(
                            s <= ws and we <= e for s, e, _ in ranges
                        ):
                            n += 1
                            break
            return n
        finally:
            if old is None:
                os.environ.pop("PII_LINE_TRIM_ENABLED", None)
            else:
                os.environ["PII_LINE_TRIM_ENABLED"] = old

    assert lekken("true") <= lekken("false")
