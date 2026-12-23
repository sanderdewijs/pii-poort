"""
Shared-secret authentication via the ``X-PII-Token`` header. Constant-time
comparison so a timing oracle can't sniff the token byte by byte.
"""

import hmac
import os

from fastapi import Header, HTTPException, status


def require_token(x_pii_token: str | None = Header(default=None)) -> None:
    expected = os.environ.get("PII_TOKEN", "")
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PII_TOKEN is not configured on the server.",
        )
    if x_pii_token is None or not hmac.compare_digest(x_pii_token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-PII-Token.",
        )
