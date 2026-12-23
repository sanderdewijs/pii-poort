"""
Backend adapter for ``llama-server`` (llama.cpp). See ``docs/decide-ontwerp.md``
§8.1 and §14.3.

Gemeten op 21-09-2026, en anders dan het ontwerp aanvankelijk aannam: de GBNF
grammatica bepaalt wél welk token gekozen wordt, maar de teruggegeven
``top_logprobs`` is een top-k over het **hele vocabulaire**. In een echte
respons stonden naast ``A`` ook ``Label`` en ``Ant``. De server normaliseert dus
niet voor ons, en op dat punt verschilt llama-server niet van de Ollama-omweg.

Daarom doet deze adapter de restricted softmax zelf: de kansen van de
labeltokens uit de top-k halen en over díe verzameling normaliseren. Dat is
correct zolang álle labels in de lijst zitten, en dat is precies wat hier wordt
afgedwongen. Wat verloren gaat is het signaal dat de som 1,0 was; daarvoor in de
plaats komt ``label_mass`` — hoeveel van de oorspronkelijke massa op de labels
lag. Ligt die laag, dan wil het model iets anders zeggen dan kiezen en is de
genormaliseerde verdeling betekenisloos.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import httpx

from decide.config import (
    PROB_SUM_TOLERANCE,
    decide_timeout,
    decide_url,
    min_label_mass,
    n_probs,
)

DEGENERAAT_ONDER = 0.01
"""Onder deze totale massa in de top-k is het antwoord stuk, niet ongunstig."""


class BackendError(RuntimeError):
    """Base for every backend failure. Each subclass maps to a `skipped` code."""

    reason = "bad_response_shape"


class Unreachable(BackendError):
    reason = "unreachable"


class Timeout(BackendError):
    reason = "timeout"


class IncompleteLabels(BackendError):
    reason = "incomplete_labels"


class LowLabelMass(BackendError):
    """Het model wil iets anders zeggen dan kiezen uit onze labels."""

    reason = "low_label_mass"


class BadResponseShape(BackendError):
    reason = "bad_response_shape"


@dataclass(frozen=True)
class ScoreResult:
    probs: dict[str, float]
    label_mass: float
    """Aandeel van de volledige kansmassa dat op de labels lag, vóór normalisatie."""

    prompt_tokens: int | None
    prefix_cache_hit: bool | None
    ms: float

    processed_tokens: int | None = None
    """``timings.prompt_n``: tokens die de server in deze call werkelijk heeft
    doorgerekend. Dit is de maat voor prefix-hergebruik, niet de wandkloktijd:
    de wandklok telt ook de tijd om een cache terug te zetten, en die is niet
    nul. Gemeten 22-09-2026: 3215 tokens in 122 ms 'koud' bestaat niet — dat
    was een prompt die uit een eerdere run nog in de servercache zat."""
    cached_tokens: int | None = None
    """``tokens_cached`` van de server, als hij dat meldt."""
    prompt_ms: float | None = None
    """``timings.prompt_ms``: de tijd die de server zelf aan de prompt toeschrijft."""


class LlamaCppBackend:
    """Three methods, so the server stays an implementation choice (§8.1)."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or decide_url()).rstrip("/")
        self.timeout = float(timeout) if timeout is not None else decide_timeout()
        self._client = client or httpx.Client()

    # -- transport ---------------------------------------------------------

    def _post(self, path: str, payload: dict) -> dict:
        try:
            response = self._client.post(
                f"{self.base_url}{path}", json=payload, timeout=self.timeout
            )
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as exc:
            raise Timeout(f"llama-server antwoordde niet binnen {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise Unreachable(f"llama-server op {self.base_url} niet bereikbaar: {exc}") from exc
        except ValueError as exc:
            raise BadResponseShape(f"llama-server gaf geen JSON terug: {exc}") from exc

    # -- interface ---------------------------------------------------------

    def health(self) -> None:
        try:
            response = self._client.get(
                f"{self.base_url}/health", timeout=min(5.0, self.timeout)
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise Unreachable(
                f"llama-server op {self.base_url} niet bereikbaar; start hem, of zet DECIDE_URL"
            ) from exc

    def props(self) -> dict:
        """Serverinstellingen. Bevat onder meer de contextgrootte per slot."""
        try:
            response = self._client.get(
                f"{self.base_url}/props", timeout=min(5.0, self.timeout)
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            raise Unreachable(f"/props niet bereikbaar op {self.base_url}: {exc}") from exc
        except ValueError as exc:
            raise BadResponseShape(f"/props gaf geen JSON terug: {exc}") from exc

    def context_size(self) -> int | None:
        """Tokens die in een slot passen, of None als de build het niet meldt.

        Waarom dit hier staat: een prompt die niet in de context past levert
        geen foutmelding maar een kapotte verdeling (gemeten 22-09-2026: de
        hele top-k rond 1e-06). Wie wil weten of dat de oorzaak is, moet het
        getal kunnen opvragen in plaats van gokken. Het veld is tussen builds
        verhuisd, vandaar twee plekken.
        """
        body = self.props()
        kandidaten = [body.get("n_ctx")]
        instellingen = body.get("default_generation_settings")
        if isinstance(instellingen, dict):
            kandidaten.append(instellingen.get("n_ctx"))
        for kandidaat in kandidaten:
            if isinstance(kandidaat, int) and kandidaat > 0:
                return kandidaat
        return None

    def tokenize(self, text: str) -> list[int]:
        body = self._post("/tokenize", {"content": text})
        tokens = body.get("tokens")
        if not isinstance(tokens, list):
            raise BadResponseShape("/tokenize gaf geen `tokens`-lijst terug")
        return tokens

    def apply_template(self, user_message: str) -> str:
        """Render through the model's own chat template, not a copy of ours."""
        body = self._post(
            "/apply-template", {"messages": [{"role": "user", "content": user_message}]}
        )
        prompt = body.get("prompt")
        if not isinstance(prompt, str):
            raise BadResponseShape("/apply-template gaf geen `prompt` terug")
        return prompt

    def score(
        self,
        prompt: str,
        letters: tuple[str, ...],
        grammar: str,
        *,
        cache_prompt: bool = True,
    ) -> ScoreResult:
        """Een forward pass, en de kansen van de labeltokens eruit.

        ``cache_prompt`` staat aan omdat §8.3 daarop rust; hij is uitzetbaar
        omdat hergebruik van de prefix een eigen foutbeeld kan geven en je dat
        alleen ziet door dezelfde prompt twee keer te sturen, met en zonder.
        In productie hoort hij aan te staan.
        """
        started = time.perf_counter()
        body = self._post(
            "/completion",
            {
                "prompt": prompt,
                "grammar": grammar,
                "n_predict": 1,
                "n_probs": max(n_probs(), len(letters)),
                "temperature": 0,
                "cache_prompt": cache_prompt,
            },
        )
        elapsed_ms = (time.perf_counter() - started) * 1000

        probs, label_mass = _label_distribution(body, letters)

        timings = body.get("timings") or {}
        prompt_ms = timings.get("prompt_ms")
        return ScoreResult(
            probs=probs,
            label_mass=label_mass,
            prompt_tokens=_maybe_int(body.get("tokens_evaluated")),
            prefix_cache_hit=_prefix_cache_hit(body, timings),
            ms=elapsed_ms,
            processed_tokens=_maybe_int(timings.get("prompt_n")),
            cached_tokens=_maybe_int(body.get("tokens_cached")),
            prompt_ms=float(prompt_ms) if isinstance(prompt_ms, (int, float)) else None,
        )


def _label_distribution(body: dict, letters: tuple[str, ...]) -> tuple[dict[str, float], float]:
    """De restricted softmax over onze labels, plus de massa die erop lag.

    Twee stappen die uit elkaar gehouden moeten worden. Eerst de kansen van de
    labeltokens uit de top-k; die zijn echte kansen over het hele vocabulaire,
    dus hun som zegt iets. Daarna normaliseren over alleen die labels, want dat
    is het antwoord waar de afnemer om vroeg.
    """
    raw = _first_position_probs(body)

    # Telt de héle teruggegeven top-k nauwelijks op, dan is het antwoord zelf
    # stuk en zegt het niets over de voorkeur van het model. Gezien op
    # 22-09-2026: een te grote prompt en een te hoge n_probs geven allebei deze
    # vorm — alle kansen rond 1e-06, ook die van het winnende token. Dat moet
    # een ander foutbeeld zijn dan "het model wil iets anders zeggen", anders
    # ga je een promptprobleem oplossen terwijl je een opstellingsprobleem hebt.
    totale_massa = sum(raw.values())
    if totale_massa < DEGENERAAT_ONDER:
        hoogste = sorted(raw.items(), key=lambda kv: -kv[1])[:5]
        raise BadResponseShape(
            f"de volledige top-k telt op tot {totale_massa:.2e} — dat is geen verdeling. "
            "Drie bekende oorzaken: de prompt past niet in n_ctx, n_probs staat te hoog, of de "
            "prefix-cache is gedeeltelijk hergebruikt (gemeten bij gemma-3; stuur dezelfde "
            "prompt met cache_prompt uit om die te scheiden). "
            f"Hoogste tokens: {hoogste}"
        )

    ontbrekend = [letter for letter in letters if letter not in raw]
    if ontbrekend:
        raise IncompleteLabels(
            f"labels zonder kans: {ontbrekend}. Nooit hernormaliseren over wat er wél kwam — "
            f"verhoog n_probs of controleer de grammatica. Teruggekregen: {sorted(raw)[:20]}"
        )

    label_probs = {letter: raw[letter] for letter in letters}
    label_mass = sum(label_probs.values())

    drempel = min_label_mass()
    if label_mass < drempel:
        hoogste = sorted(raw.items(), key=lambda kv: -kv[1])[:5]
        raise LowLabelMass(
            f"slechts {label_mass:.3f} van de kansmassa lag op de labels (drempel {drempel}). "
            f"Het model wil iets anders zeggen; hoogste tokens: {hoogste}"
        )

    probs = {letter: kans / label_mass for letter, kans in label_probs.items()}
    assert abs(sum(probs.values()) - 1.0) <= PROB_SUM_TOLERANCE  # eigen rekenwerk
    return probs, label_mass


def _first_position_probs(body: dict) -> dict[str, float]:
    """Kansen op de antwoordpositie, over de bekende llama.cpp-responsvormen.

    De veldnamen zijn tussen versies verschoven. We accepteren de twee bekende
    vormen en weigeren de rest in plaats van te raden — een verkeerde gok
    levert hier getallen op die er prima uitzien.
    """
    entries = body.get("completion_probabilities")
    if not isinstance(entries, list) or not entries:
        raise BadResponseShape(
            "geen `completion_probabilities` in het antwoord; draait deze llama.cpp-build "
            "met n_probs-ondersteuning? Pin de versie in requirements-decide.txt."
        )

    entry = entries[0]
    if isinstance(entry.get("probs"), list):
        return _collect(entry["probs"], "tok_str", "prob", exponentiate=False)
    if isinstance(entry.get("top_logprobs"), list):
        return _collect(entry["top_logprobs"], "token", "logprob", exponentiate=True)
    raise BadResponseShape(
        f"onbekende vorm van completion_probabilities: velden {sorted(entry)}"
    )


def _collect(items: list, key: str, value: str, *, exponentiate: bool) -> dict[str, float]:
    out: dict[str, float] = {}
    for item in items:
        token = item.get(key)
        number = item.get(value)
        if not isinstance(token, str) or not isinstance(number, int | float):
            raise BadResponseShape(f"onbruikbare entry in completion_probabilities: {item!r}")
        # Templates may put a leading space on the answer token; " A" and "A"
        # are different token ids for the same letter, so both map to "A".
        #
        # Sum them — never let the last one win. Measured 22-09-2026 with
        # gemma-3: from ~170 prompt tokens a ' A' at 1e-09 entered the top-20
        # *after* the 'A' at 0.999998, stripped to the same key, and replaced
        # it. The head of the distribution vanished in our code while the
        # server's answer was fine. The same mechanism explains why n_probs 64
        # "degenerated" on Qwen: a longer list is more likely to contain a
        # whitespace variant of the winner. The sum is the probability of the
        # letter regardless of how the tokenizer spells it, within one softmax.
        sleutel = token.strip()
        kans = math.exp(number) if exponentiate else float(number)
        out[sleutel] = out.get(sleutel, 0.0) + kans
    return out


def _maybe_int(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _prefix_cache_hit(body: dict, timings: dict) -> bool | None:
    """True when the server reused a cached prefix. None when it does not say."""
    evaluated = body.get("tokens_evaluated")
    cached = body.get("tokens_cached")
    if isinstance(evaluated, int) and isinstance(cached, int):
        return cached > 0
    prompt_n = timings.get("prompt_n")
    if isinstance(prompt_n, int) and isinstance(evaluated, int):
        return prompt_n < evaluated
    return None
