"""
Shadowlab configuration, environment-driven like the service itself.

Everything is config and nothing is a hardcoded path, because the same
analyzer must eventually run server-side (the Mac stage is a dev-phase
construct — see the design doc).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class ShadowlabConfig:
    endpoint: str
    token: str
    vault_id: str
    source: str
    manifest_dir: Path
    export_dir: Path
    inbox_dir: Path
    findings_dir: Path
    report_dir: Path
    fixtures_dir: Path
    review_dir: Path

    @classmethod
    def from_env(cls, *, require_token: bool = True) -> ShadowlabConfig:
        load_dotenv()
        token = os.environ.get("PII_TOKEN", "")
        if require_token and not token:
            raise RuntimeError("PII_TOKEN is not configured.")
        return cls(
            endpoint=os.environ.get("PII_ENDPOINT", "http://127.0.0.1:8000"),
            token=token,
            vault_id=os.environ.get("SHADOWLAB_VAULT_ID", "shadowlab"),
            # Default changed 01-08-2026: canaries use a distinct source so
            # export can filter synthetic traffic without vault_id alone.
            # Rows/manifests created before this keep the source of the
            # calling application.
            source=os.environ.get("SHADOWLAB_SOURCE", "shadowlab-canary"),
            manifest_dir=Path(
                os.environ.get("SHADOWLAB_MANIFEST_DIR", "data/shadowlab")
            ),
            export_dir=Path(
                os.environ.get("SHADOWLAB_EXPORT_DIR", "data/shadowlab/export")
            ),
            inbox_dir=Path(
                os.environ.get("SHADOWLAB_INBOX_DIR", "data/shadowlab/inbox")
            ),
            findings_dir=Path(
                os.environ.get("SHADOWLAB_FINDINGS_DIR", "data/shadowlab/findings")
            ),
            report_dir=Path(
                os.environ.get("SHADOWLAB_REPORT_DIR", "data/shadowlab/reports")
            ),
            # Eigen map, buiten findings en rapporten: de ijkset is
            # synthetisch en permanent, en valt daarom bewust buiten de
            # bewaartermijn die op snippetmateriaal staat.
            fixtures_dir=Path(
                os.environ.get("SHADOWLAB_FIXTURES_DIR", "data/shadowlab/fixtures")
            ),
            # Eigen map, want dit valt bewust buiten de bewaartermijn: het
            # grootboek bevat geen dossiertekst, alleen oordelen.
            review_dir=Path(
                os.environ.get("SHADOWLAB_REVIEW_DIR", "data/shadowlab/review")
            ),
        )
