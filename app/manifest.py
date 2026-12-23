"""
Manifest layer: caller-supplied known entities.

The calling application usually already knows who the parties in a
document are — case parties, client names, counterparty organisations.
That knowledge is strictly better than anything a recognizer can infer,
so manifest matches outrank every other layer (see ``pseudonymizer``).

Each entry groups the aliases of a single real-world entity, so
"J. de Boer", "De Boer" and "BOER" all pseudonymize to the *same* token.
Downstream LLMs then see one coherent party instead of three strangers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# An alias shorter than this matches too much prose to be safe as a
# whole-word rule (initials like "S", particles like "de").
MIN_ALIAS_LENGTH = 2


@dataclass(frozen=True)
class ManifestEntry:
    """One real-world entity and every alias it may appear under."""

    entity_type: str
    aliases: tuple[str, ...]
    canonical: str


@dataclass(frozen=True)
class ManifestMatch:
    start: int
    end: int
    entity_type: str
    canonical: str
    alias: str


def build_entries(raw_entries: list[dict]) -> list[ManifestEntry]:
    """
    Normalise the request payload into entries. Blank and too-short
    aliases are dropped rather than rejected: a caller shipping a party
    list shouldn't get a 422 because one alias was an empty string.
    """
    entries: list[ManifestEntry] = []
    for raw in raw_entries:
        entity_type = str(raw["type"]).strip().upper()
        aliases = tuple(
            dict.fromkeys(  # de-dupe, preserve order
                alias.strip()
                for alias in raw.get("values", [])
                if alias and len(alias.strip()) >= MIN_ALIAS_LENGTH
            )
        )
        if not entity_type or not aliases:
            continue
        canonical = str(raw.get("canonical") or aliases[0]).strip()
        entries.append(
            ManifestEntry(entity_type=entity_type, aliases=aliases, canonical=canonical)
        )
    return entries


def find_matches(text: str, entries: list[ManifestEntry]) -> list[ManifestMatch]:
    """
    Every whole-word, case-insensitive occurrence of every alias.

    Overlap between aliases (and between entries) is *not* resolved here
    — the pseudonymizer owns that, so it can weigh manifest hits against
    the other layers in one pass.
    """
    matches: list[ManifestMatch] = []
    for entry in entries:
        for alias in entry.aliases:
            pattern = _pattern_for(alias)
            if pattern is None:
                continue
            for m in pattern.finditer(text):
                matches.append(
                    ManifestMatch(
                        start=m.start(),
                        end=m.end(),
                        entity_type=entry.entity_type,
                        canonical=entry.canonical,
                        alias=alias,
                    )
                )
    return matches


def _pattern_for(alias: str) -> re.Pattern[str] | None:
    """
    Case-insensitive, whitespace-tolerant, whole-word matcher for one alias.

    Internal runs of whitespace become ``\\s+`` so a name broken across a
    line wrap still matches. Word-boundary lookarounds are applied only
    where the alias actually starts/ends on a word character — otherwise
    an alias like "B.V." could never match.
    """
    parts = [re.escape(part) for part in alias.split()]
    if not parts:
        return None

    body = r"\s+".join(parts)
    prefix = r"(?<!\w)" if _is_word_char(alias[0]) else ""
    suffix = r"(?!\w)" if _is_word_char(alias[-1]) else ""
    return re.compile(f"{prefix}{body}{suffix}", re.IGNORECASE)


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_"
