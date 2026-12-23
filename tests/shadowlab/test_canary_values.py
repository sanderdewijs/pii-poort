"""Canary value generators: valid checksums, safe ranges, real formats."""

from __future__ import annotations

import random
import re

import pytest

from shadowlab.canary import values


@pytest.fixture
def rng() -> random.Random:
    return random.Random(42)


class TestBSN:
    def test_valid_elfproef_and_test_range(self, rng: random.Random) -> None:
        for _ in range(500):
            bsn = values.generate_bsn(rng).canonical
            assert len(bsn) == 9
            assert values.passes_elfproef(bsn)
            # RvIG test range: never issued to a real citizen.
            assert 999970000 <= int(bsn) <= 999999999

    def test_elfproef_rejects_known_bad(self) -> None:
        assert not values.passes_elfproef("999970001")  # off-by-one check digit
        assert not values.passes_elfproef("000000000")
        assert not values.passes_elfproef("12345")

    def test_elfproef_matches_app_recognizer(self, rng: random.Random) -> None:
        """The constructive helper here and the validator in app.recognizers
        must never drift apart — this is the guard."""
        nl_bsn = pytest.importorskip("app.recognizers.nl_bsn")
        for _ in range(100):
            bsn = values.generate_bsn(rng).canonical
            assert nl_bsn.passes_elfproef(bsn)


class TestIBAN:
    def test_valid_mod97_and_fictitious_bank(self, rng: random.Random) -> None:
        for _ in range(200):
            iban = values.generate_iban(rng).canonical
            assert values.passes_mod97(iban)
            assert iban[4:8] == "TSTB"  # not a real Dutch bank code

    def test_mod97_matches_app_recognizer(self, rng: random.Random) -> None:
        nl_iban = pytest.importorskip("app.recognizers.nl_iban")
        for _ in range(50):
            iban = values.generate_iban(rng).canonical
            assert nl_iban.passes_mod97(iban)


class TestOtherValues:
    def test_person_shapes(self, rng: random.Random) -> None:
        seen_tussen = seen_compound = False
        for _ in range(200):
            name = values.generate_person(rng).canonical
            assert len(name.split()) >= 2
            seen_tussen = seen_tussen or any(
                t in name.split() for t in ("van", "de", "ter")
            )
            seen_compound = seen_compound or "-" in name
        assert seen_tussen and seen_compound, "generator must cover hard name shapes"

    def test_email_reserved_domain(self, rng: random.Random) -> None:
        for _ in range(100):
            email = values.generate_email(rng).canonical
            assert email.endswith("@example.nl")
            assert re.fullmatch(r"[a-z.']+@example\.nl", email)

    def test_phone_format(self, rng: random.Random) -> None:
        for _ in range(100):
            assert re.fullmatch(r"06\d{8}", values.generate_phone(rng).canonical)

    def test_address_postcode_valid(self, rng: random.Random) -> None:
        for _ in range(300):
            address = values.generate_address(rng).canonical
            match = re.search(r"\b(\d{4}) ([A-Z]{2})\b", address)
            assert match, address
            assert match.group(2) not in {"SA", "SD", "SS"}

    def test_all_generators_registered(self, rng: random.Random) -> None:
        for entity_type, generator in values.GENERATORS.items():
            value = generator(rng)
            assert value.type == entity_type
            assert value.canonical
