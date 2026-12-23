"""
Dutch street addresses — street + house number, optionally with postcode
and city, as a single span.

Why this exists
---------------
Until now there was no address recognizer at all. An address produced two
unrelated spans: NL_POSTCODE from a regex and LOCATION from spaCy. The
street and house number — the half that actually points at a front door —
were never claimed by anything, and the golden corpus recorded that as a
soft ``[[ADDRESS?:…]]`` known-miss.

Shadowlab measured the consequence: 135 partial leaks between 01-08-2026
and 07-08-2026, every single one of them the street name. Not once did a
whole address leak, and not once was one fully redacted. The postcode was
always masked, the city usually, the street never.

Postcode as the anchor, not a gazetteer
---------------------------------------
The high-confidence pattern does not need to know Dutch street names. A
Dutch postcode (``5803 CS``) is unambiguous enough that "capitalised word
+ house number" immediately before one is an address, whatever the word
is. That is why the first pattern reaches over the postcode to the city
and takes the lot as one span: no street list to maintain, no coverage
gap for streets nobody thought of, and — because it is one span — nothing
left in between to leak.

A gazetteer was considered and rejected. The full set of Dutch street
names is ~400k entries, it goes stale, and it would still miss the
misspellings that free text is full of. The suffix list below is only
needed for the *second* pattern, where there is no postcode to anchor on.

Score 0.9 is load-bearing
-------------------------
``_candidate_sort_key`` in ``pseudonymizer`` weighs score *before* length:
``(layer, -score, -length, start)``. NL_POSTCODE is a 0.5 pattern, but
with its context words nearby ("adres", "postcode") the enhancer lifts it
to 0.85. At anything below that the postcode wins the overlap, the
address is trimmed around it, and we are back to three spans and a
leaking street. 0.9 is what buys the single span. The bare
street+number pattern gets 0.6 — it clears the 0.4 service threshold but
claims nothing it should not.

Case-sensitive on purpose
-------------------------
Presidio compiles patterns with ``DOTALL|MULTILINE|IGNORECASE``. The whole
street/city construction leans on capitalisation to tell a proper name
from a common noun, so IGNORECASE is dropped — same lesson as
``nl_postcode`` and ``nl_polis``. Without it, "de kerkstraat is
afgesloten" is an address.

Accepted failure modes
----------------------
- One-word streets without a postcode (``Markt 12``, ``Berg 5``) are
  missed by the second pattern: the street word must have at least three
  characters before its suffix, or every "Weg 5" and "Hof 3" in free text
  becomes an address. With a postcode present the first pattern catches
  them anyway, which is the right side to fail on.
- ``-land`` is a real but rare street suffix and a very common country
  and province ending, so ``_NOT_A_STREET`` carries the difference. The
  measured false positive was "Nederland 1".
- ``-ring`` was deliberately left out of the suffix list: it is rare in
  street names and common in Dutch nouns ("Vergadering 3",
  "Verzekering 2").
"""

import re

from presidio_analyzer import Pattern, PatternRecognizer

from app.recognizers.nl_postcode import has_disqualifying_suffix

# Presidio default is DOTALL|MULTILINE|IGNORECASE; omit IGNORECASE so the
# capitalisation signal survives (see module docstring).
_CASE_SENSITIVE_FLAGS = re.DOTALL | re.MULTILINE

_U = "A-ZÀ-ÖØ-Þ"
"""Uppercase letters including the accents Dutch proper names use."""

_L = "a-zà-öø-ÿ"
"""Lowercase letters, same range."""

_SUFFIX = (
    r"(?:straatje|straat|laantje|laan|wegje|weg|dreef|hofje|hof|kade|stede|horst"
    r"|plein|singel|gracht|dijk|pad|park|baan|steeg|berg|akker|wal|markt|burg"
    r"|veld|erf|haven|hoek|kamp|land|oord)"
)
"""Endings that make a capitalised word a street name.

Longer variants come first so the alternation prefers ``straatje`` over
``straat``; the trailing ``\\b`` would reject the short one anyway.
"""

_STREET_WORD = rf"[{_U}][{_L}{_U}'’-]{{2,}}{_SUFFIX}\b"
"""Capital + at least two more characters + a street ending.

The length floor is what keeps bare suffix words out: ``Berg``, ``Weg``,
``Hof`` and ``Markt`` are all too short to satisfy it.
"""

_TITLE = (
    r"(?:Burgemeester|Burg\.|Professor|Prof\.|Doctor|Dr\.|Generaal|Gen\.|Koningin"
    r"|Koning|Prinses|Prins|Jonkheer|Jhr\.|Pastoor|Past\.|Sint|St\.|Baron|Graaf"
    r"|Majoor|Mgr\.|Ds\.|Ir\.|Mr\.|Oude|Nieuwe|Korte|Lange|Grote|Kleine|Van|Von"
    r"|Ten|Ter|Op)"
)
"""Words that may precede a street name (``Van Alkemadelaan``).

A closed list on purpose. An open "any capitalised word" slot swallowed
the verb in "Woont Turfschipperslaan 3" during calibration.
"""

_TUSSEN = r"(?:van|de|der|den|het|'t|ten|ter|te)"
"""Dutch name particles, lowercase — ``Burgemeester de Withstraat``."""

_CAP = rf"[{_U}][{_L}{_U}'’-]+\.?"

_PREFIX = rf"(?:(?:{_TITLE}\s+)+|(?:{_CAP}\s+{_TUSSEN}\s+))?"
"""Either a run of titles, or one capitalised word followed by a particle.

The second branch is what makes ``Burgemeester de Withstraat`` work: the
street word itself is ``Withstraat``, and everything before it has to be
claimed by the prefix or it stays in the text.
"""

_STREET = rf"(?:{_PREFIX}{_STREET_WORD}|Postbus)"

_NUMBER = (
    r"\d{1,4}(?:\s?[-–/]\s?\d{1,4})?"
    r"(?:[-\s]?(?:bis|hs|hoog|zw|rd)\b|\s?[a-zA-Z](?![a-zA-Zà-ÿ0-9]))?"
)
"""House number with an optional addition.

The single-letter addition carries a negative lookahead so that
``Dorpsstraat 12 in Zwolle`` stops after ``12`` instead of eating the
``i`` of ``in``. Multi-letter additions come from a closed list.
"""

_POSTCODE = r"[1-9][0-9]{3}\s?[A-Za-z]{2}"

_CITY = (
    rf"(?:(?:Den|De|Ter|Het|Sint|St\.)\s+)?(?:'s-|'t\s)?[{_U}][{_L}'’-]+"
    rf"(?:[ -](?:aan|op|bij|den|de|der|en|ter)[ -](?:den[ -]|de[ -])?[{_U}][{_L}'’-]+)?"
)
"""City name, including the compound forms (``Alphen aan den Rijn``,
``'s-Gravenhage``). No trailing period: a sentence-final ``Alkmaar.``
would otherwise be claimed with its punctuation, and a winning span is
never edge-stripped the way a trimmed remainder is."""

_POSTCODE_IN_MATCH = re.compile(_POSTCODE)

_NOT_A_STREET = frozenset(
    {
        # Countries and provinces ending in -land; "Nederland 1" was the
        # measured false positive.
        "Nederland", "Engeland", "Duitsland", "Frankrijk", "Ierland", "IJsland",
        "Finland", "Zwitserland", "Rusland", "Griekenland", "Thailand",
        "Groenland", "Lapland", "Zeeland", "Gelderland", "Friesland",
        "Flevoland",
        # Common nouns that happen to end in a street suffix.
        "Buitenland", "Binnenland", "Vaderland", "Platteland", "Bouwland",
        "Grasland", "Bouwplan",
    }
)

_FIRST_WORD = re.compile(rf"^[{_U}][{_L}{_U}'’-]+")


def is_deny_listed_street(pattern_text: str) -> bool:
    """True when the match opens with a word that is never a street name.

    Reject-only guard, mirroring ``has_disqualifying_suffix`` on the
    postcode recognizer: it never returns a positive verdict.
    """
    match = _FIRST_WORD.match(pattern_text)
    if match is None:
        return False
    return match.group(0) in _NOT_A_STREET


class DutchStreetAddressRecognizer(PatternRecognizer):
    PATTERNS = [
        # Postcode-anchored: street + number + postcode + optional city as
        # one span. Score must clear a context-boosted NL_POSTCODE (0.85).
        Pattern(
            "NL adres met postcode",
            rf"\b{_STREET}\s+{_NUMBER}[ \t]*[,;]?\s+{_POSTCODE}\b"
            rf"(?:[ \t]*,?[ \t]*{_CITY})?",
            0.9,
        ),
        # No postcode to anchor on: the suffix list carries the weight.
        Pattern(
            "NL straat en huisnummer",
            rf"\b{_STREET}\s+{_NUMBER}",
            0.6,
        ),
    ]
    CONTEXT = ["adres", "woont", "woonachtig", "huisbezoek", "postadres", "bezoekadres"]

    def __init__(self) -> None:
        super().__init__(
            supported_entity="ADDRESS",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language="nl",
            global_regex_flags=_CASE_SENSITIVE_FLAGS,
        )

    def validate_result(self, pattern_text: str) -> bool | None:
        """``False`` rejects outright; ``None`` leaves the verdict to the
        pattern score and context boost. Never ``True`` — same convention
        as the other Dutch recognizers.
        """
        if is_deny_listed_street(pattern_text):
            return False
        postcode = _POSTCODE_IN_MATCH.search(pattern_text)
        if postcode is not None and has_disqualifying_suffix(postcode.group(0)):
            return False
        return None
