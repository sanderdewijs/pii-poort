"""De rommel-canary's: recall op vrije invoer én ground truth voor de rollen.

Twee dingen tegelijk, en beide kunnen stil scheefgroeien. De rol staat in het
manifest, dus een sjabloon waarvan de tekst de rol niet draagt levert een
verkeerd label op waar later een kalibratie op gefit wordt — en dan is het
getal dat eruit komt precies zo betrouwbaar als deze sjablonen zijn.

Zie docs/decide-ontwerp.md §14.1 (stap 4) en docs/annotatielaag-en-rag-keten.md §5.
"""

from __future__ import annotations

import random

import pytest

from shadowlab.canary.templates import (
    TEMPLATE_SET_VERSION,
    TEMPLATES,
    TEMPLATES_BY_ID,
    mangle_lowercase,
    render,
)

ROLLEN = {"CLIENT", "WEDERPARTIJ", "GEMACHTIGDE", "GETUIGE", "DERDE", "GEEN"}

ROMMEL = [t for t in TEMPLATES if t.difficulty == "rommel"]


def test_de_rommelgroep_bestaat() -> None:
    assert ROMMEL, "geen sjablonen met difficulty 'rommel'"
    assert TEMPLATE_SET_VERSION >= 4, (
        "de sjabloonset is uitgebreid maar TEMPLATE_SET_VERSION niet opgehoogd; "
        "dan is een recallbreuk niet te onderscheiden van een regressie"
    )


def test_alleen_de_rommelgroep_draagt_rollen() -> None:
    """Een gegokte rol in de ground truth is erger dan geen rol: de logregels
    in de andere groepen dragen geen rol, dus daar hoort ook niets te staan."""
    for template in TEMPLATES:
        rollen = {spec.role for spec in template.fields.values() if spec.role}
        if template.difficulty == "rommel":
            assert rollen, f"{template.id} zit in rommel maar draagt geen rol"
        else:
            assert not rollen, f"{template.id} draagt een rol buiten de rommelgroep"


def test_elke_rol_uit_het_schema_komt_voor() -> None:
    """Een label zonder voorbeelden krijgt geen bruikbare kalibratie."""
    gedekt = {
        spec.role for t in ROMMEL for spec in t.fields.values() if spec.role
    }
    assert gedekt == ROLLEN, f"niet gedekt: {sorted(ROLLEN - gedekt) or '-'}"


def test_rollen_blijven_binnen_de_gesloten_lijst() -> None:
    for template in ROMMEL:
        for naam, spec in template.fields.items():
            assert spec.role in ROLLEN, f"{template.id}/{naam}: rol {spec.role!r} bestaat niet"


def test_de_rol_reist_mee_naar_de_injection() -> None:
    rendered = render(TEMPLATES_BY_ID["rommel_client_en_wederpartij"], random.Random(7))

    rollen = {i.role for i in rendered.injections}
    assert rollen == {"CLIENT", "WEDERPARTIJ"}
    for injection in rendered.injections:
        assert injection.surface in rendered.text


def test_bestaande_sjablonen_krijgen_role_none() -> None:
    """Additief: manifesten van vóór v4 dragen het veld niet, nieuwe dragen null."""
    rendered = render(TEMPLATES_BY_ID["plain_intake"], random.Random(3))

    assert all(i.role is None for i in rendered.injections)


def test_rommel_levert_kleine_letters_op() -> None:
    """De vorm waar de ner-laag op zakt; zonder dit meet de groep niets nieuws."""
    rendered = render(TEMPLATES_BY_ID["rommel_geen_interpunctie"], random.Random(11))

    for injection in rendered.injections:
        assert injection.surface == injection.surface.lower()
        assert injection.canonical != injection.surface


def test_mangle_lowercase_laat_de_waarde_vindbaar() -> None:
    assert mangle_lowercase("Anna de Wildeboer", random.Random(1)) == "anna de wildeboer"


@pytest.mark.parametrize("template", ROMMEL, ids=lambda t: t.id)
def test_elk_rommelsjabloon_rendert_en_vindt_zijn_waarden_terug(template) -> None:
    rendered = render(template, random.Random(5))

    assert rendered.difficulty == "rommel"
    assert len(rendered.injections) == len(template.fields)
    for injection in rendered.injections:
        assert rendered.text[injection.start:injection.start + len(injection.surface)] == (
            injection.surface
        )
