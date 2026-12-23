"""
Environment-driven configuration, mirroring the resolver + ``DEFAULT_``
convention used by ``shadowlab/analyze/layer_ollama.py``.

The package reads ``DECIDE_*``; the redactor keeps its own ``PII_*`` prefix for
the switch that decides whether it uses this package at all. See
``docs/decide-ontwerp.md`` §14.2.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_URL = "http://127.0.0.1:8081"
"""llama-server. Deliberately not 11434 — that is Ollama (§8.1)."""

DEFAULT_MODEL = "qwen3-4b-instruct-2507"
DEFAULT_QUANT = "Q4_K_M"
DEFAULT_TIMEOUT = 10.0

DEFAULT_N_PROBS = 20
"""Hoeveel tokens we uit de top-k terugvragen.

De top-k gaat over het hele vocabulaire (§8.1), dus je wilt er ruim genoeg om
alle labels te vangen. Maar niet onbeperkt: op de build van 21-09-2026 gaf
n_probs=64 een degenereerde verdeling terug (alle kansen ~1e-9, het
winnende token afwezig) terwijl 16 een normale opleverde. llama.cpp kapte dit
historisch af rond 20. Verhogen mag, maar controleer het met
``scripts/decide_smoke.py`` en niet op gevoel.
"""

PROB_SUM_TOLERANCE = 1e-3
"""Slack on our own renormalisation; a sanity assert, not a server check (§14.3)."""

DEFAULT_MIN_LABEL_MASS = 0.5
"""Hoeveel van de volledige kansmassa minstens op de labels moet liggen.

De server geeft een top-k over het hele vocabulaire terug, niet een verdeling
die tot onze labels beperkt is (§8.1). Ligt het grootste deel van de massa
ergens anders, dan wil het model iets anders zeggen dan kiezen, en is de
genormaliseerde verdeling betekenisloos. 0,5 is een startwaarde, geen meting —
herzien zodra er kalibratiedata ligt.
"""


def decide_home() -> Path:
    raw = os.environ.get("DECIDE_HOME", "").strip()
    return Path(raw) if raw else REPO_ROOT


def decide_url() -> str:
    raw = os.environ.get("DECIDE_URL", DEFAULT_URL)
    return (raw or "").strip().rstrip("/") or DEFAULT_URL


def decide_model() -> str:
    raw = os.environ.get("DECIDE_MODEL", DEFAULT_MODEL)
    return (raw or "").strip() or DEFAULT_MODEL


def decide_quant() -> str:
    raw = os.environ.get("DECIDE_QUANT", DEFAULT_QUANT)
    return (raw or "").strip() or DEFAULT_QUANT


def n_probs() -> int:
    raw = os.environ.get("DECIDE_N_PROBS", str(DEFAULT_N_PROBS))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_N_PROBS
    return value if value > 0 else DEFAULT_N_PROBS


def min_label_mass() -> float:
    raw = os.environ.get("DECIDE_MIN_LABEL_MASS", str(DEFAULT_MIN_LABEL_MASS))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_MIN_LABEL_MASS
    return value if 0.0 <= value <= 1.0 else DEFAULT_MIN_LABEL_MASS


def decide_timeout() -> float:
    raw = os.environ.get("DECIDE_TIMEOUT", str(DEFAULT_TIMEOUT))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT
