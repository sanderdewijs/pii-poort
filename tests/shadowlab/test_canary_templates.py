"""Template rendering: surfaces, offsets, manglers, difficulty coverage."""

from __future__ import annotations

import random

import pytest

from shadowlab.canary import templates


@pytest.fixture
def rng() -> random.Random:
    return random.Random(7)


class TestCatalogue:
    def test_ids_unique(self) -> None:
        ids = [t.id for t in templates.TEMPLATES]
        assert len(ids) == len(set(ids))

    def test_all_difficulties_covered(self) -> None:
        # ``rommel`` kwam erbij in sjabloonset v4 (21-09-2026). Deze verzameling
        # staat hier hard zodat een nieuwe moeilijkheidsgraad niet stil binnen-
        # sluipt: het rapport toont recall per graad, en een ongeziene graad
        # verdwijnt daar in een restbak.
        assert {t.difficulty for t in templates.TEMPLATES} == {
            "plain",
            "embedded",
            "mangled",
            "rommel",
        }

    def test_difficulty_matches_id_prefix(self) -> None:
        for t in templates.TEMPLATES:
            assert t.id.startswith(t.difficulty), t.id

    def test_every_in_scope_type_has_at_least_three_templates(self) -> None:
        # Per-type dekking zodat een uniforme trekking elk in-scope type genoeg
        # vaak raakt voor een eigen betrouwbaarheidsinterval in de go/no-go-
        # meting (KPI-spec §10). POLIS en NL_IBAN waren tot v3 te dun.
        from collections import Counter

        in_scope = {
            "NL_BSN", "PERSON", "ADDRESS", "NL_IBAN",
            "NL_PHONE", "POLIS", "EMAIL_ADDRESS",
        }
        coverage: Counter[str] = Counter()
        for t in templates.TEMPLATES:
            for ftype in {spec.type for spec in t.fields.values()}:
                coverage[ftype] += 1
        thin = {typ: coverage[typ] for typ in in_scope if coverage[typ] < 3}
        assert not thin, f"in-scope typen met < 3 sjablonen: {thin}"


class TestRendering:
    def test_every_template_renders_with_correct_offsets(self, rng: random.Random) -> None:
        for template in templates.TEMPLATES:
            for _ in range(20):
                rendered = templates.render(template, rng)
                assert "${" not in rendered.text, "unsubstituted placeholder left behind"
                assert len(rendered.injections) == len(template.fields)
                for inj in rendered.injections:
                    end = inj.start + len(inj.surface)
                    assert rendered.text[inj.start:end] == inj.surface

    def test_mangled_surface_differs_from_canonical(self, rng: random.Random) -> None:
        for template_id in ("mangled_bsn_grouped", "mangled_phone_intl"):
            template = templates.TEMPLATES_BY_ID[template_id]
            rendered = templates.render(template, rng)
            (inj,) = rendered.injections
            assert inj.surface != inj.canonical
            # Digits survive mangling — only the formatting changed.
            digits = lambda s: "".join(c for c in s if c.isdigit())  # noqa: E731
            assert digits(inj.surface).endswith(digits(inj.canonical)[-8:])

    def test_plain_surface_equals_canonical(self, rng: random.Random) -> None:
        template = templates.TEMPLATES_BY_ID["plain_intake"]
        rendered = templates.render(template, rng)
        for inj in rendered.injections:
            assert inj.surface == inj.canonical


class TestManglers:
    def test_bsn_grouped_keeps_digits(self, rng: random.Random) -> None:
        out = templates.mangle_bsn_grouped("999971234", rng)
        assert "".join(c for c in out if c.isdigit()) == "999971234"
        assert out != "999971234"

    def test_linebreak_preserves_words(self, rng: random.Random) -> None:
        out = templates.mangle_linebreak("Jeroen van der Wildeboer", rng)
        assert "\n" in out
        assert out.replace("\n", " ") == "Jeroen van der Wildeboer"

    def test_typo_changes_exactly_two_adjacent_chars(self, rng: random.Random) -> None:
        original = "Marieke Kastermans"
        out = templates.mangle_typo(original, rng)
        assert out != original
        assert sorted(out) == sorted(original)
        diffs = [i for i, (a, b) in enumerate(zip(original, out, strict=True)) if a != b]
        assert len(diffs) == 2 and diffs[1] == diffs[0] + 1

    def test_phone_intl_form(self, rng: random.Random) -> None:
        out = templates.mangle_phone_intl("0612345678", rng)
        assert out == "+31 6 1234 5678"


def test_production_derived_templates_inject_a_name_between_other_pii() -> None:
    """De blinde vlek uit de eerste reviewronde: een naam tussen redacties.

    Bijna alle bevestigde lekken stonden pál naast waarden
    die de redactor wél weghaalde. Geen enkel bestaand sjabloon injecteerde
    die vorm, dus bleef de fout onmeetbaar.
    """
    import random

    from shadowlab.canary.templates import TEMPLATES_BY_ID, render

    rendered = render(TEMPLATES_BY_ID["embedded_naam_tussen_redacties"], random.Random(1))

    types = [i.type for i in rendered.injections]
    assert "PERSON" in types
    assert len([t for t in types if t != "PERSON"]) >= 2


def test_production_derived_templates_cover_the_label_line_blind_spot() -> None:
    """Meerdere gemiste namen stonden achter een kopregel met dubbele punt."""
    import random

    from shadowlab.canary.templates import TEMPLATES_BY_ID, render

    rendered = render(TEMPLATES_BY_ID["embedded_naam_achter_kopregel"], random.Random(1))

    assert ":" in rendered.text
    assert any(i.type == "PERSON" for i in rendered.injections)
