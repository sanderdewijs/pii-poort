"""
Layer C — Ollama dual-pass residual-PII detection.

Two independent prompts per chunk (generic + type-focused NL); the union of
substring-verified quotes counts. Transport is HTTP to a local Ollama
``/api/chat`` endpoint via httpx. Default analyze stays dependency-light
(Presidio only); enable with ``--layers presidio,gliner,ollama``.

Chunking (~1500 chars, 200 overlap, whitespace-friendly) reuses
``app.gliner_scan.chunk_text`` with Ollama-specific sizes so the algorithm
stays shared without importing shadowlab from app.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Any

import httpx

from app.gliner_scan import chunk_text
from shadowlab.analyze.layer_presidio import snippet

LayerFn = Callable[[str, dict[str, Any]], list[dict[str, Any]]]

CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "qwen3:14b"
DEFAULT_OLLAMA_TIMEOUT = 120.0

# Types nudged in both prompts (free-form still accepted from the model).
_TYPE_NUDGE = (
    "PERSON, ADDRESS, NL_BSN, NL_PHONE, NL_POSTCODE, "
    "EMAIL_ADDRESS, NL_IBAN, DATE_TIME, OTHER"
)

# Double braces so str.replace / format placeholders stay unambiguous;
# rendered prompts keep single braces in the JSON contract.
_JSON_SHAPE_INSTRUCTION = (
    "Antwoord uitsluitend met JSON in precies dit formaat:\n"
    '{{"findings": [{{"type": "...", "quote": "<letterlijke substring uit de tekst>", '
    '"motivatie": "..."}}]}}\n'
    "De quote MOET een letterlijke, exacte substring uit de tekst zijn "
    "(geen parafrase, geen normalisatie, geen correctie). "
    'Als er niets is, geef {{"findings": []}}.\n'
    f"Gebruik bij voorkeur deze types: {_TYPE_NUDGE}."
)

PASS1_PROMPT = (
    "Je bent een privacy-analist. Zoek in de onderstaande Nederlandse tekst "
    "alle persoonsgegevens: vind alle persoonsgegevens die een persoon "
    "kunnen identificeren of herleidbaar maken.\n\n"
    f"{_JSON_SHAPE_INSTRUCTION}\n\n"
    "Tekst:\n{chunk}"
)

PASS2_PROMPT = (
    "Je bent een privacy-analist gespecialiseerd in Nederlandse persoonsgegevens. "
    "Doorzoek de onderstaande tekst gericht op deze typen (met NL-voorbeelden):\n"
    "- BSN-vormen: 9 cijfers, ook gespatieerd (bijv. 999990123 of 9999 90 123)\n"
    "- Namen met tussenvoegsels en/of initialen "
    "(bijv. J. van der Berg, Marieke de Vries)\n"
    "- Postcode+huisnummer-combinaties (bijv. 1234 AB 12)\n"
    "- Telefoonnummers (bijv. 06-12345678, +31 6 12345678)\n"
    "- E-mailadressen\n"
    "- IBAN (bijv. NL91ABNA0417164300)\n"
    "- Geboortedata (bijv. 12-03-1985, 12 maart 1985)\n\n"
    f"{_JSON_SHAPE_INSTRUCTION}\n\n"
    "Tekst:\n{chunk}"
)

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def shadowlab_ollama_url() -> str:
    raw = os.environ.get("SHADOWLAB_OLLAMA_URL", DEFAULT_OLLAMA_URL)
    return (raw or "").strip().rstrip("/") or DEFAULT_OLLAMA_URL


def shadowlab_ollama_model() -> str:
    raw = os.environ.get("SHADOWLAB_OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL)
    return (raw or "").strip() or DEFAULT_OLLAMA_MODEL


def shadowlab_ollama_timeout() -> float:
    raw = os.environ.get(
        "SHADOWLAB_OLLAMA_TIMEOUT", str(DEFAULT_OLLAMA_TIMEOUT)
    )
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_OLLAMA_TIMEOUT
    return value if value > 0 else DEFAULT_OLLAMA_TIMEOUT


def _strip_thinking(text: str) -> str:
    """Remove qwen3-style ``<think>...</think>`` wrappers before JSON parse."""
    return _THINK_RE.sub("", text).strip()


def _find_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """Non-overlapping substring matches of ``needle`` in ``text``."""
    if not needle:
        return []
    out: list[tuple[int, int]] = []
    start = 0
    while True:
        idx = text.find(needle, start)
        if idx < 0:
            break
        end = idx + len(needle)
        out.append((idx, end))
        start = end
    return out


def parse_ollama_findings_payload(content: str) -> list[dict[str, Any]] | None:
    """Parse dual-pass model output into a findings list.

    Returns ``None`` on unrecoverable malformed JSON (caller increments
    ``parse_failures``). Strips thinking wrappers and accepts the first JSON
    object when extra prose surrounds it.
    """
    if content is None:
        return None
    cleaned = _strip_thinking(str(content))
    if not cleaned:
        return None

    data = _loads_first_json_object(cleaned)
    if data is None:
        return None
    if not isinstance(data, dict):
        return None
    findings = data.get("findings", [])
    if findings is None:
        return []
    if not isinstance(findings, list):
        return None
    return findings


def _loads_first_json_object(text: str) -> Any | None:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    if start < 0:
        return None
    try:
        decoder = json.JSONDecoder()
        data, _end = decoder.raw_decode(text[start:])
        return data
    except json.JSONDecodeError:
        return None


def build_pass_prompt(pass_number: int, chunk: str) -> str:
    """Render pass 1 or 2 prompt with the chunk text filled in."""
    if pass_number == 1:
        template = PASS1_PROMPT
    elif pass_number == 2:
        template = PASS2_PROMPT
    else:
        raise ValueError(f"Onbekende pass: {pass_number}")
    # Templates double JSON braces (``{{`` → ``{``); ``{chunk}`` is the insert.
    return template.format(chunk=chunk)


def ping_ollama(client: httpx.Client, base_url: str) -> None:
    """GET ``/api/version``; raise RuntimeError with a Dutch message if down."""
    url = f"{base_url.rstrip('/')}/api/version"
    try:
        response = client.get(url, timeout=min(10.0, shadowlab_ollama_timeout()))
        response.raise_for_status()
    except Exception as exc:
        raise RuntimeError(
            f"Ollama niet bereikbaar op {base_url}; "
            "draait `ollama serve` / brew services start ollama?"
        ) from exc


def ollama_chat(
    client: httpx.Client,
    *,
    base_url: str,
    model: str,
    prompt: str,
    timeout: float,
) -> str:
    """POST ``/api/chat`` with temperature 0 and JSON format; return content."""
    endpoint = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "format": "json",
        "stream": False,
        "options": {"temperature": 0},
    }
    response = client.post(endpoint, json=payload, timeout=timeout)
    response.raise_for_status()
    body = response.json()
    message = body.get("message") or {}
    content = message.get("content")
    if content is None:
        # Some Ollama versions expose a top-level ``response`` field.
        content = body.get("response", "")
    return str(content or "")


def create_ollama_layer(
    *,
    client: httpx.Client | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float | None = None,
) -> LayerFn:
    """Factory: ping Ollama once, return a dual-pass layer callable.

    Optional kwargs exist for tests (inject MockTransport client / overrides).
    """
    resolved_url = (base_url or shadowlab_ollama_url()).rstrip("/")
    resolved_model = model or shadowlab_ollama_model()
    resolved_timeout = (
        float(timeout) if timeout is not None else shadowlab_ollama_timeout()
    )

    owns_client = client is None
    http = client if client is not None else httpx.Client()
    try:
        ping_ollama(http, resolved_url)
    except Exception:
        if owns_client:
            http.close()
        raise

    stats: dict[str, int] = {"parse_failures": 0, "discarded": 0}

    def reset_stats() -> None:
        stats["parse_failures"] = 0
        stats["discarded"] = 0

    def analyze_layer(
        masked_text: str, record: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if not masked_text:
            return []

        request_id = record.get("request_id")
        # (type, start, end) → sorted unique pass numbers that saw it
        union: dict[tuple[str, int, int], set[int]] = {}

        chunks = chunk_text(
            masked_text,
            chunk_size=CHUNK_SIZE,
            overlap=CHUNK_OVERLAP,
        )
        for abs_start, chunk in chunks:
            for pass_number in (1, 2):
                prompt = build_pass_prompt(pass_number, chunk)
                try:
                    raw = ollama_chat(
                        http,
                        base_url=resolved_url,
                        model=resolved_model,
                        prompt=prompt,
                        timeout=resolved_timeout,
                    )
                except Exception:
                    # Transport/API errors: treat like a failed pass, keep batch alive.
                    stats["parse_failures"] += 1
                    continue

                findings_raw = parse_ollama_findings_payload(raw)
                if findings_raw is None:
                    stats["parse_failures"] += 1
                    continue

                for item in findings_raw:
                    if not isinstance(item, dict):
                        stats["discarded"] += 1
                        continue
                    quote = item.get("quote")
                    if not isinstance(quote, str) or not quote:
                        stats["discarded"] += 1
                        continue
                    if quote not in chunk:
                        # Hallucination: model invented a span.
                        stats["discarded"] += 1
                        continue

                    pii_type = item.get("type") or "OTHER"
                    if not isinstance(pii_type, str) or not pii_type.strip():
                        pii_type = "OTHER"
                    else:
                        pii_type = pii_type.strip()

                    for local_start, local_end in _find_occurrences(chunk, quote):
                        full_start = abs_start + local_start
                        full_end = abs_start + local_end
                        key = (pii_type, full_start, full_end)
                        union.setdefault(key, set()).add(pass_number)

        findings: list[dict[str, Any]] = []
        for (pii_type, start, end), passes in sorted(
            union.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])
        ):
            findings.append(
                {
                    "request_id": request_id,
                    "layer": "ollama",
                    "type": pii_type,
                    "start": start,
                    "end": end,
                    "snippet": snippet(masked_text, start, end),
                    "score": 0.0,
                    "passes": sorted(passes),
                }
            )
        return findings

    analyze_layer.stats = stats  # type: ignore[attr-defined]
    analyze_layer.reset_stats = reset_stats  # type: ignore[attr-defined]
    return analyze_layer


__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "DEFAULT_OLLAMA_MODEL",
    "DEFAULT_OLLAMA_TIMEOUT",
    "DEFAULT_OLLAMA_URL",
    "PASS1_PROMPT",
    "PASS2_PROMPT",
    "build_pass_prompt",
    "create_ollama_layer",
    "ollama_chat",
    "parse_ollama_findings_payload",
    "ping_ollama",
    "shadowlab_ollama_model",
    "shadowlab_ollama_timeout",
    "shadowlab_ollama_url",
]
