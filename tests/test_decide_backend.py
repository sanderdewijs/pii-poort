"""Backendadapter: de invarianten die voorkomen dat een onvolledig antwoord
eruitziet als een volledig antwoord.

Aanleiding staat in docs/decide-ontwerp.md §8.1. De Ollama-omweg normaliseert
stil over een top-k waar een label buiten kan vallen; deze adapter weigert dat
en faalt luid. Die weigering is het enige wat dit onderscheidt van de route die
we juist afwezen, dus hij verdient tests zonder model.
"""

from __future__ import annotations

import math

import httpx
import pytest

from decide.backend import (
    BadResponseShape,
    IncompleteLabels,
    LlamaCppBackend,
    LowLabelMass,
    Timeout,
    Unreachable,
)

LETTERS = ("A", "B", "C")
GRAMMAR = "root ::= [A-C]"


def _backend(handler) -> LlamaCppBackend:
    return LlamaCppBackend(
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        base_url="http://llama.test",
        timeout=5.0,
    )


def _completion(body: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/completion"):
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={"error": request.url.path})

    return handler


def _oude_vorm(kansen: dict[str, float], **extra) -> dict:
    return {
        "completion_probabilities": [
            {"content": "A", "probs": [{"tok_str": t, "prob": p} for t, p in kansen.items()]}
        ],
        **extra,
    }


def _nieuwe_vorm(kansen: dict[str, float], **extra) -> dict:
    return {
        "completion_probabilities": [
            {
                "token": "A",
                "top_logprobs": [
                    {"token": t, "logprob": math.log(p)} for t, p in kansen.items()
                ],
            }
        ],
        **extra,
    }


class TestResponsevormen:
    """De veldnamen zijn tussen llama.cpp-versies verschoven (§14.3)."""

    @pytest.mark.parametrize("bouwer", [_oude_vorm, _nieuwe_vorm])
    def test_leest_beide_bekende_vormen(self, bouwer) -> None:
        backend = _backend(_completion(bouwer({"A": 0.7, "B": 0.2, "C": 0.1})))

        result = backend.score("prompt", LETTERS, GRAMMAR)

        assert result.probs == pytest.approx({"A": 0.7, "B": 0.2, "C": 0.1}, abs=1e-9)
        assert result.ms >= 0

    def test_negeert_een_voorloopspatie_op_het_antwoordtoken(self) -> None:
        """Chat templates zetten er soms een spatie voor; " A" en "A" zijn
        verschillende token-IDs maar hetzelfde label."""
        backend = _backend(_completion(_oude_vorm({" A": 0.7, " B": 0.2, " C": 0.1})))

        assert backend.score("prompt", LETTERS, GRAMMAR).probs["A"] == pytest.approx(0.7)

    def test_een_spatievariant_in_de_staart_overschrijft_de_winnaar_niet(self) -> None:
        """Gemeten 22-09-2026 met gemma-3: vanaf ~170 prompttokens schuift ' A'
        (spatie-A, 1e-09) de top-20 binnen, ná 'A' (0,999998). Beide strippen
        naar "A". De oude code liet de laatste winnen en gooide zo zelf de kop
        van de verdeling weg — de server had niets fout gedaan. Dit is de
        regressietest voor wat drie verkeerde verdenkingen heeft gekost."""
        kansen = {"A": 0.999998, "**": 1.0e-6, "B": 8e-7, "C": 1e-7, " A": 3e-9}
        backend = _backend(_completion(_nieuwe_vorm(kansen)))

        result = backend.score("prompt", LETTERS, GRAMMAR)

        assert result.label_mass == pytest.approx(0.999998 + 8e-7 + 1e-7 + 3e-9, rel=1e-6)
        assert result.probs["A"] == pytest.approx(1.0, abs=1e-5)

    def test_weigert_een_onbekende_vorm(self) -> None:
        body = {"completion_probabilities": [{"iets_nieuws": []}]}

        with pytest.raises(BadResponseShape, match="onbekende vorm"):
            _backend(_completion(body)).score("prompt", LETTERS, GRAMMAR)

    def test_weigert_een_antwoord_zonder_kansen(self) -> None:
        with pytest.raises(BadResponseShape, match="n_probs"):
            _backend(_completion({"content": "A"})).score("prompt", LETTERS, GRAMMAR)


class TestInvarianten:
    """Gemeten gedrag, geen aanname: de top-k gaat over het hele vocabulaire, dus
    de server normaliseert niet voor ons. Deze klasse bewaakt wat we daarvoor in
    de plaats doen."""

    def test_weigert_een_ontbrekend_label_in_plaats_van_te_hernormaliseren(self) -> None:
        backend = _backend(_completion(_oude_vorm({"A": 0.8, "B": 0.2})))

        with pytest.raises(IncompleteLabels, match=r"labels zonder kans: \['C'\]"):
            backend.score("prompt", LETTERS, GRAMMAR)

    def test_normaliseert_zelf_over_de_labels(self) -> None:
        """De server geeft ook niet-labeltokens terug; die tellen mee voor de
        massa maar niet voor het antwoord."""
        backend = _backend(
            _completion(_oude_vorm({"A": 0.45, "B": 0.15, "C": 0.10, "Label": 0.30}))
        )

        result = backend.score("prompt", LETTERS, GRAMMAR)

        assert set(result.probs) == set(LETTERS)
        assert sum(result.probs.values()) == pytest.approx(1.0)
        assert result.probs["A"] == pytest.approx(0.45 / 0.70)
        assert result.label_mass == pytest.approx(0.70)

    def test_weigert_als_de_labels_nauwelijks_massa_hebben(self) -> None:
        """Dan wil het model iets anders zeggen dan kiezen, en is de
        genormaliseerde verdeling betekenisloos."""
        backend = _backend(
            _completion(_oude_vorm({"A": 0.06, "B": 0.03, "C": 0.01, "Label": 0.90}))
        )

        with pytest.raises(LowLabelMass, match="van de kansmassa lag op de labels"):
            backend.score("prompt", LETTERS, GRAMMAR)

    def test_een_overtuigd_model_levert_massa_bijna_een(self) -> None:
        """Zoals in de eerste echte meting: A op ~1,0, tweede keuze een
        niet-labeltoken op e^-13,8."""
        backend = _backend(
            _completion(_oude_vorm({"A": 0.999, "B": 1e-7, "C": 1e-7, "Label": 1e-6}))
        )

        result = backend.score("prompt", LETTERS, GRAMMAR)

        assert result.label_mass == pytest.approx(0.999, abs=1e-3)
        assert result.probs["A"] == pytest.approx(1.0, abs=1e-3)


class TestTransport:
    def test_timeout_wordt_een_eigen_reden(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("te traag", request=request)

        with pytest.raises(Timeout) as exc:
            _backend(handler).score("prompt", LETTERS, GRAMMAR)
        assert exc.value.reason == "timeout"

    def test_onbereikbaar_wordt_een_eigen_reden(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("weg", request=request)

        with pytest.raises(Unreachable) as exc:
            _backend(handler).health()
        assert exc.value.reason == "unreachable"

    def test_tokenize_geeft_token_ids(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"tokens": [32]})

        assert _backend(handler).tokenize("A") == [32]

    def test_apply_template_gebruikt_de_server_en_niet_onze_eigen_kopie(self) -> None:
        gezien: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            gezien["path"] = request.url.path
            return httpx.Response(200, json={"prompt": "<|user|>hoi<|assistant|>"})

        assert _backend(handler).apply_template("hoi").endswith("<|assistant|>")
        assert gezien["path"].endswith("/apply-template")


def test_stuurt_grammatica_en_geen_decode_lus() -> None:
    """§3.1: er wordt nooit een tweede positie gevraagd."""
    verzonden: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        verzonden.update(json.loads(request.content))
        return httpx.Response(200, json=_oude_vorm({"A": 0.7, "B": 0.2, "C": 0.1}))

    _backend(handler).score("prompt", LETTERS, GRAMMAR)

    assert verzonden["grammar"] == GRAMMAR
    assert verzonden["n_predict"] == 1
    assert verzonden["temperature"] == 0
    assert verzonden["cache_prompt"] is True
    assert verzonden["n_probs"] >= len(LETTERS)
