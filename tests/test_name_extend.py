"""
Naam-uitbreiding: eerst de pure span-rekenkunde, daarna het servicepad.

De eerste helft draait zonder spaCy — ``extend_span`` is puur een functie
van tekst en offsets. De tweede helft heeft het model nodig omdat het punt
juist is wat spaCy *niet* levert.
"""

import pytest

from app.caps_rescan import CAPS_DENYLIST
from app.name_extend import (
    NAME_STOPWORDS,
    extend_span,
    name_extend_enabled,
)


def _extended(text: str, seed: str) -> str | None:
    """De uitgebreide span voor ``seed`` in ``text``, of ``None``."""
    start = text.index(seed)
    end = extend_span(text, start, start + len(seed))
    return None if end is None else text[start:end]


# --- Uitbreiden naar rechts --------------------------------------------------


@pytest.mark.parametrize(
    "text,seed,expected",
    [
        # De vijf gemeten lekpatronen.
        ("mevrouw Ruben in 't Sterrenburg belt", "Ruben", "Ruben in 't Sterrenburg"),
        ("mevrouw Femek Roelvink-Slotemaker belt", "Femek", "Femek Roelvink-Slotemaker"),
        ("mevrouw Ilse de Veenuhizen belt", "Ilse de", "Ilse de Veenuhizen"),
        ("bewindvoerder van Femke\nZwiersen over", "Femke", "Femke\nZwiersen"),
        ("cliënt Ilse Zwiersen meldt", "Ilse", "Ilse Zwiersen"),
        # Overige tussenvoegselvormen.
        ("dhr Pieter van der Zwiersen is", "Pieter", "Pieter van der Zwiersen"),
        ("dhr Casper op de Zwiersen is", "Casper", "Casper op de Zwiersen"),
        ("dhr Willem in 't Kraaijenbrink is", "Willem", "Willem in 't Kraaijenbrink"),
    ],
)
def test_extends_over_particles_and_capitalised_words(
    text: str, seed: str, expected: str
) -> None:
    assert _extended(text, seed) == expected


def test_trailing_whitespace_on_the_seed_is_ignored() -> None:
    """spaCy levert soms 'Ruben   ' inclusief spaties; zonder rstrip zou de
    eis van minstens één scheidingsteken meteen falen."""
    text = "Ruben   Sterrenburg belt"
    assert extend_span(text, 0, 8) == len("Ruben   Sterrenburg")


def test_span_never_ends_on_a_particle() -> None:
    """``Ilse de,`` is geen naam — zonder hoofdletterwoord erachter levert
    de pas niets op."""
    assert _extended("mevrouw Ilse de, en verder", "Ilse") is None


def test_token_budget_stops_a_run_of_capitals() -> None:
    text = "Ilse Aaa Bbb Ccc Ddd Eee"
    assert _extended(text, "Ilse") == "Ilse Aaa Bbb Ccc"


# --- De vier remmen ----------------------------------------------------------


@pytest.mark.parametrize(
    "text,seed",
    [
        ("Beste Sanne, Hartelijk dank voor", "Sanne"),
        ("Ik sprak Jan. Vervolgens ging ik", "Jan"),
        ("cliënt Ilse: Zwiersen is de moeder", "Ilse"),
        ("patiënt Ilse (Zwiersen) meldt", "Ilse"),
    ],
)
def test_punctuation_is_a_hard_stop(text: str, seed: str) -> None:
    """De belangrijkste rem, en gratis: de scheiding mag alleen witruimte
    zijn, dus elk leesteken beëindigt de uitbreiding."""
    assert _extended(text, seed) is None


@pytest.mark.parametrize(
    "text,seed",
    [
        ("cliënt Ilse in Zwolle woont", "Ilse"),
        ("cliënt Jan uit Amsterdam belt", "Jan"),
        ("cliënt Piet op Texel verblijft", "Piet"),
        ("cliënt Ilse aan Zee is", "Ilse"),
    ],
)
def test_risky_prepositions_need_an_article(text: str, seed: str) -> None:
    """``in``, ``op``, ``uit`` en ``aan`` zijn óók gewone voorzetsels.
    Zonder deze rem pakt de uitbreiding de plaatsnaam mee."""
    assert _extended(text, seed) is None


def test_the_same_prepositions_do_extend_with_an_article() -> None:
    """De keerzijde van bovenstaande rem: mét lidwoord is het wél een
    tussenvoegsel."""
    assert (
        _extended("cliënt Ilse op de Veenhuizen belt", "Ilse")
        == "Ilse op de Veenhuizen"
    )


@pytest.mark.parametrize(
    "word", ["Ziekenhuis", "UMCG", "Isala", "Woensdag", "Betreft", "Mevrouw"]
)
def test_denylisted_words_stop_the_extension(word: str) -> None:
    text = f"cliënt Ilse van het {word} verder"
    assert _extended(text, "Ilse") is None


def test_caps_denylist_is_reused_not_copied() -> None:
    """Eén bron van waarheid voor briefwendingen: als ``caps_rescan`` er
    een toevoegt, moet deze pas hem ook kennen."""
    from app import name_extend

    assert name_extend.CAPS_DENYLIST is CAPS_DENYLIST
    assert not (NAME_STOPWORDS & CAPS_DENYLIST), "dubbel onderhoud"


def test_digits_and_list_markers_stop_the_extension() -> None:
    assert _extended("cliënt Ilse 1974 geboren", "Ilse") is None
    assert _extended("Namen:\nIlse\n- Zwiersen", "Ilse") is None


def test_only_one_line_break_is_crossed() -> None:
    """Twee regeleindes is een nieuwe alinea, geen doorlopende naam."""
    assert _extended("bewindvoerder Femke\n\nZwiersen over", "Femke") is None


def test_toggle_default_is_on() -> None:
    assert name_extend_enabled() is True


# --- Het servicepad ----------------------------------------------------------

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import select_spans  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def redacted_types(analyzer, text: str) -> dict[str, str]:
    """Map van geredigeerde tekst → entiteitstype, via het echte servicepad."""
    results = analyze_text(analyzer, text, None)
    return {text[c.start : c.end]: c.entity_type for c in select_spans(text, results, [])}


@pytest.mark.parametrize(
    "text,surname",
    [
        ("Terugbelverzoek: mevrouw Ruben in 't Sterrenburg belt.", "Sterrenburg"),
        ("Terugbelverzoek: mevrouw Femek Roelvink-Slotemaker belt.", "Slotemaker"),
        ("Terugbelverzoek: mevrouw Ilse de Veenuhizen belt.", "Veenuhizen"),
        ("Bewindvoerder van Femke\nZwiersen gewijzigd.", "Zwiersen"),
        ("Terugbelverzoek: mevrouw Ilse Zwiersen belt.", "Zwiersen"),
    ],
)
def test_measured_leak_patterns_are_covered_whole(
    analyzer, text: str, surname: str
) -> None:
    """De vijf oppervlakken die shadowlab als partial-lek registreerde."""
    covered = any(
        surname in span and entity == "PERSON"
        for span, entity in redacted_types(analyzer, text).items()
    )
    assert covered, f"{surname} bleef ongeredigeerd: {redacted_types(analyzer, text)}"


@pytest.mark.parametrize(
    "text,clean",
    [
        ("Beste Sanne, Hartelijk dank voor uw bericht.", "Hartelijk"),
        ("Mijn zoon Kevin was er ook bij.", "was"),
        ("Ik ben in het Isala gezien door de internist.", "Isala"),
        ("Ik heb de ziekte van Pfeiffer gehad, jaren geleden.", "gehad"),
    ],
)
def test_neighbouring_words_stay_clean(analyzer, text: str, clean: str) -> None:
    """Over-redactie is goedkoper dan lekkage, maar niet gratis: een
    geredigeerd ``Isala`` sloopt de klinische context."""
    redacted = redacted_types(analyzer, text)
    assert not any(clean in span for span in redacted), (
        f"{clean!r} werd onterecht meegenomen: {redacted}"
    )


def test_disabling_the_pass_restores_the_blind_spot(
    analyzer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bewijst dat déze pas de winst veroorzaakt, niet iets anders.

    Sinds 05-12-2026 dekt ook de aanspreekvormpas deze zin (``mevrouw`` +
    naam, ``samengestelde-namen-ontwerp.md`` §4.3). Die gaat hier uit, zodat
    de test blijft meten wat ``name_extend`` zelf bijdraagt.
    """
    monkeypatch.setenv("PII_NAME_EXTEND_ENABLED", "false")
    monkeypatch.setenv("PII_SALUTATION_RESCAN_ENABLED", "false")
    text = "Terugbelverzoek: mevrouw Ruben in 't Sterrenburg belt."

    covered = any("Sterrenburg" in span for span in redacted_types(analyzer, text))

    assert not covered


def test_extension_keeps_ner_priority(analyzer) -> None:
    """De uitbreiding is positioneel geraden. Kreeg ze regex-prioriteit,
    dan zou ze elke echte patroonmatch overrulen."""
    text = "Terugbelverzoek: mevrouw Ilse Zwiersen belt."
    spans = select_spans(text, analyze_text(analyzer, text, None), [])
    person = next(c for c in spans if c.entity_type == "PERSON")
    assert person.layer == "ner"
