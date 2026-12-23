"""
Canary runner: injects rendered canaries through the *real* service route
(``POST /v1/pseudonymize``) and appends ground truth to a manifest.

The whole point is measuring the chain as it actually runs, so there is no
shortcut past the HTTP API. The manifest links each injection to the
service's ``request_id``, which is also the shadow-log primary key — that
join is what later turns "redacted text" into "measured recall".

The manifest itself contains the unredacted canary values. That is
acceptable (they are synthetic by construction, see ``values.py``) but it
travels over the same secured channel as the exports, never anything more
public.
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import httpx

from shadowlab.canary.templates import (
    TEMPLATE_SET_VERSION,
    TEMPLATES,
    RenderedCanary,
    render,
)
from shadowlab.config import ShadowlabConfig

MANIFEST_VERSION = 1


class CanaryRunner:
    def __init__(
        self,
        config: ShadowlabConfig,
        client: httpx.Client | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._config = config
        self._rng = rng if rng is not None else random.Random()
        self._client = client if client is not None else httpx.Client(
            base_url=config.endpoint,
            headers={"X-PII-Token": config.token},
            timeout=30.0,
        )

    def run(self, count: int, *, dry_run: bool = False) -> list[dict]:
        """Render and send ``count`` canaries; return the manifest entries.

        ``dry_run`` renders and writes the manifest with ``request_id: null``
        but never touches the service — for eyeballing templates safely.
        """
        entries = []
        for _ in range(count):
            rendered = render(self._rng.choice(TEMPLATES), self._rng)
            request_id = None if dry_run else self._send(rendered)
            entries.append(self._manifest_entry(rendered, request_id))
        self._append_manifest(entries)
        return entries

    def _send(self, rendered: RenderedCanary) -> str:
        response = self._client.post(
            "/v1/pseudonymize",
            json={
                "text": rendered.text,
                "vault_id": self._config.vault_id,
                "context": {"source": self._config.source},
            },
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"pseudonymize failed ({response.status_code}): {response.text[:200]}"
            )
        return response.json()["request_id"]

    def _manifest_entry(self, rendered: RenderedCanary, request_id: str | None) -> dict:
        return {
            "manifest_version": MANIFEST_VERSION,
            "request_id": request_id,
            "vault_id": self._config.vault_id,
            "source": self._config.source,
            "timestamp": datetime.now(UTC).isoformat(),
            "template_id": rendered.template_id,
            # Zonder dit veld is een recallbreuk door een gewijzigde
            # sjabloonset niet te onderscheiden van een regressie in de
            # redactor. Manifesten van vóór 18-08-2026 dragen het niet;
            # die gelden als generatie 1.
            "template_set": TEMPLATE_SET_VERSION,
            "difficulty": rendered.difficulty,
            "injections": [asdict(i) for i in rendered.injections],
        }

    def _append_manifest(self, entries: list[dict]) -> Path:
        self._config.manifest_dir.mkdir(parents=True, exist_ok=True)
        path = self._config.manifest_dir / (
            f"canary-manifest-{datetime.now(UTC):%Y%m%d}.jsonl"
        )
        with path.open("a", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return path
