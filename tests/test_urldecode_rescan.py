"""
URL-herscan: eerst de lengte-behoudende normalisatie, daarna het servicepad.

De lengtegarantie is het hele fundament — klopt die niet, dan verschuiven
alle offsets erna en redigeert de service de verkeerde tekens.
"""

import pytest

from app.urldecode_rescan import (
    REPLACEMENTS,
    find_encoded_runs,
    normalize_encoded,
    urldecode_rescan_enabled,
)

# --- Lengte-behoudende normalisatie -----------------------------------------


@pytest.mark.parametrize("escape,replacement", sorted(REPLACEMENTS.items()))
def test_every_replacement_is_the_same_length(escape: str, replacement: str) -> None:
    assert len(escape) == len(replacement)


@pytest.mark.parametrize(
    "text",
    [
        "GET /clienten?name=Yvonne%20van%20Wildeboer&pagina=2 200 34ms",
        "?naam=Gerben%20in%20%27t%20Lindeboom",
        "?email=ruben.aardenburg%40example.nl",
        "?q=M%2E%20el%20Amrani",
        "naam=Kees+Storm&bron=formulier",
        "gewone tekst zonder escapes",
    ],
)
def test_normalisation_never_changes_the_length(text: str) -> None:
    normalized = normalize_encoded(text)
    assert normalized is not None
    assert len(normalized) == len(text)


def test_apostrophe_stays_attached_to_the_following_letter() -> None:
    """``%27`` wordt ``"  '"`` en niet ``" ' "``, anders valt ``'t`` uiteen
    in een losse apostrof en een losse t, en is het geen tussenvoegsel meer."""
    assert normalize_encoded("in%20%27t%20Lindeboom") == "in     't   Lindeboom"


def test_period_stays_attached_to_the_preceding_letter() -> None:
    """Spiegelbeeld: een punt hoort bij het woord ervóór, dus die staat
    vooraan in de vervanging."""
    assert normalize_encoded("M%2E%20el") == "M.     el"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Kees+Storm", "Kees Storm"),
        ("a+b", "a b"),
        ("1+1=2", "1+1=2"),  # geen letters eromheen
        ("waarde+ 3", "waarde+ 3"),
        ("+31 6 12345678", "+31 6 12345678"),  # telefoonnummer blijft heel
    ],
)
def test_plus_is_only_a_space_between_two_letters(text: str, expected: str) -> None:
    assert normalize_encoded(text) == expected


def test_lowercase_escapes_are_handled_too() -> None:
    assert normalize_encoded("Kees%2estorm") == "Kees.  storm"


# --- Kostenrem ---------------------------------------------------------------


def test_no_escapes_means_no_work() -> None:
    """Zonder escapes moet de herscan meteen afhaken, anders betaal je een
    tweede spaCy-ronde voor elke gewone zin."""
    assert find_encoded_runs("Terugbelverzoek: mevrouw Ilse Zwiersen belt.") == []


def test_runs_cover_both_escape_styles() -> None:
    runs = find_encoded_runs("naam=Kees+Storm&q=Ilse%20Zwiersen")
    assert len(runs) == 2


def test_toggle_default_is_on() -> None:
    assert urldecode_rescan_enabled() is True


# --- Het servicepad ----------------------------------------------------------

spacy = pytest.importorskip("spacy")

if not spacy.util.is_package("nl_core_news_lg"):
    pytest.skip("nl_core_news_lg not installed", allow_module_level=True)

from app.analyzer import analyze_text, get_analyzer  # noqa: E402
from app.pseudonymizer import pseudonymize_text, restore_text, select_spans  # noqa: E402


@pytest.fixture(scope="module")
def analyzer():
    return get_analyzer()


def redacted_spans(analyzer, text: str) -> dict[str, str]:
    results = analyze_text(analyzer, text, None)
    return {text[c.start : c.end]: c.entity_type for c in select_spans(text, results, [])}


@pytest.mark.parametrize(
    "text,surname",
    [
        ("GET /clienten?name=Yvonne%20van%20Wildeboer&p=2 200 34ms", "Wildeboer"),
        ("GET /zoek?q=Casper%20Zwiersen&p=1 200 12ms", "Zwiersen"),
        ("GET /zoek?naam=Kees+Storm&bron=web 200 9ms", "Storm"),
    ],
)
def test_urlencoded_names_are_redacted_whole(
    analyzer, text: str, surname: str
) -> None:
    """Het gat dat 30 van de 39 volledig gemiste PERSON-canary's veroorzaakte."""
    covered = any(
        surname in span and entity == "PERSON"
        for span, entity in redacted_spans(analyzer, text).items()
    )
    assert covered, f"{surname} bleef ongeredigeerd: {redacted_spans(analyzer, text)}"


def test_the_vault_stores_the_original_encoded_text(analyzer, temp_vault) -> None:
    """De offsets van de kopie gelden voor het origineel, dus wat er in de
    vault belandt is de geëncodeerde brontekst — en die komt er
    byte-voor-byte weer uit."""
    text = "GET /clienten?name=Casper%20Zwiersen&p=2 200 34ms"
    results = analyze_text(analyzer, text, None)
    redacted, _ = pseudonymize_text(text, "test", results, temp_vault)

    assert "Casper" not in redacted
    assert "Zwiersen" not in redacted
    assert restore_text(redacted, "test", temp_vault) == text


def test_extension_runs_on_the_decoded_copy(analyzer) -> None:
    """Op het origineel zou de naam-uitbreiding op de eerste ``%`` stoppen;
    dat ze dat niet doet is het bewijs dat ze binnen de herscan draait."""
    text = "GET /clienten?name=Yvonne%20van%20Wildeboer&p=2 200"
    spans = redacted_spans(analyzer, text)
    person = [span for span, entity in spans.items() if entity == "PERSON"]
    assert any("%20van%20" in span for span in person), person


def test_disabling_the_rescan_restores_the_blind_spot(
    analyzer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PII_URLDECODE_RESCAN_ENABLED", "false")
    text = "GET /clienten?name=Yvonne%20van%20Wildeboer&p=2 200 34ms"

    covered = any("Wildeboer" in span for span in redacted_spans(analyzer, text))

    assert not covered
