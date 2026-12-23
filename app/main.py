"""
FastAPI entrypoint. The calling application talks to these routes
directly; see the README for the request and response shapes.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Iterable

from fastapi import Depends, FastAPI, HTTPException, status

from app.analyzer import analyze_text, filter_entities, get_analyzer
from app.audit import log_pseudonymize, log_shadow
from app.auth import require_token
from app.gliner_scan import (
    gliner_importable,
    scan_text,
    verify_relation_filter_enabled,
    verify_threshold,
)
from app.manifest import build_entries, find_matches
from app.pseudonymizer import (
    PseudonymizedSpan,
    mask_tokens,
    pseudonymize_text,
    restore_text,
    select_spans,
)
from app.relation_filter import filter_relation_suspicions
from app.schemas import (
    AnalyzeRequest,
    AnalyzeResponse,
    DepseudonymizeRequest,
    DepseudonymizeResponse,
    KnownEntity,
    PseudonymizeRequest,
    PseudonymizeResponse,
    Span,
    Suspicion,
    VerifyRequest,
    VerifyResponse,
)
from app.vault import Vault, VaultConfig

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
logger = logging.getLogger("pii-poort")

app = FastAPI(title="pii-poort", version="0.1.1")

_vault: Vault | None = None


def get_vault() -> Vault:
    global _vault
    if _vault is None:
        _vault = Vault(VaultConfig.from_env())
    return _vault


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict[str, object]:
    vault_ok = get_vault().is_writable()
    # Accessing the analyzer triggers spaCy model load (cached after first call).
    try:
        get_analyzer()
        analyzer_ok = True
    except Exception as exc:  # noqa: BLE001 — readiness probe must not raise
        logger.warning("Analyzer not ready: %s", exc)
        analyzer_ok = False

    ready = vault_ok and analyzer_ok
    if not ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"vault": vault_ok, "analyzer": analyzer_ok},
        )
    return {"status": "ready", "vault": vault_ok, "analyzer": analyzer_ok}


@app.post(
    "/v1/pseudonymize",
    response_model=PseudonymizeResponse,
    dependencies=[Depends(require_token)],
)
def pseudonymize(req: PseudonymizeRequest) -> PseudonymizeResponse:
    if req.text == "":
        return PseudonymizeResponse(
            redacted_text="",
            spans=[],
            vault_id=req.vault_id,
            request_id=_make_request_id(),
        )

    analyzer = get_analyzer()
    entities = filter_entities(analyzer, req.entity_types, req.excluded_entity_types)
    results = analyze_text(analyzer, req.text, entities)
    manifest_matches = _manifest_matches(req.text, req.known_entities)

    vault = get_vault()
    redacted, spans = pseudonymize_text(
        req.text, req.vault_id, results, vault, manifest_matches
    )

    request_id = _make_request_id()
    source = req.context.source if req.context else None
    log_pseudonymize(
        vault=vault,
        request_id=request_id,
        vault_id=req.vault_id,
        source=source,
        spans=spans,
    )
    log_shadow(
        vault=vault,
        request_id=request_id,
        vault_id=req.vault_id,
        source=source,
        spans=spans,
        redacted_text=redacted,
    )

    return PseudonymizeResponse(
        redacted_text=redacted,
        spans=list(_spans_to_schema(spans)),
        vault_id=req.vault_id,
        request_id=request_id,
    )


@app.post(
    "/v1/depseudonymize",
    response_model=DepseudonymizeResponse,
    dependencies=[Depends(require_token)],
)
def depseudonymize(req: DepseudonymizeRequest) -> DepseudonymizeResponse:
    if req.text == "":
        return DepseudonymizeResponse(restored_text="")

    restored = restore_text(req.text, req.vault_id, get_vault())
    return DepseudonymizeResponse(restored_text=restored)


@app.post(
    "/v1/analyze",
    response_model=AnalyzeResponse,
    dependencies=[Depends(require_token)],
)
def analyze(req: AnalyzeRequest) -> AnalyzeResponse:
    if req.text == "":
        return AnalyzeResponse(spans=[])

    analyzer = get_analyzer()
    entities = filter_entities(analyzer, req.entity_types, req.excluded_entity_types)
    results = analyze_text(analyzer, req.text, entities)
    manifest_matches = _manifest_matches(req.text, req.known_entities)

    # Same layer-priority resolution as /v1/pseudonymize, so a dry run
    # here predicts exactly what redaction would do.
    spans = [
        Span(
            start=c.start,
            end=c.end,
            type=c.entity_type,
            score=c.score,
            recognizer=c.recognizer,
            layer=c.layer,
        )
        for c in select_spans(req.text, results, manifest_matches)
    ]
    return AnalyzeResponse(spans=spans)


@app.post(
    "/v1/verify",
    response_model=VerifyResponse,
    dependencies=[Depends(require_token)],
)
def verify(req: VerifyRequest) -> VerifyResponse:
    """Independent residual-PII gate before LLM triage.

    Rescanning with the same engine that produced the redaction is a
    tautology — it finds nothing new. This endpoint always runs standalone
    GLiNER (calibrated service mapping, no location), regardless of
    ``PII_GLINER_ENABLED``. Tokens are masked first so the model does not
    flag ``<PERSON_…>`` placeholders. No vault mutation, no shadow log.
    """
    request_id = _make_request_id()
    if req.text == "":
        return VerifyResponse(
            status="clean", suspicions=[], request_id=request_id
        )

    if not gliner_importable():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "GLiNER is niet beschikbaar voor /v1/verify. "
                "Installeer met: pip install -r requirements-gliner.txt"
            ),
        )

    masked = mask_tokens(req.text)
    threshold = verify_threshold()
    findings = scan_text(masked, threshold=threshold)
    filtered = 0
    if verify_relation_filter_enabled():
        findings, filtered = filter_relation_suspicions(masked, findings, _verify_vocab())
    suspicions = [
        Suspicion(
            start=f.start,
            end=f.end,
            type=f.type,
            score=f.score,
        )
        for f in findings
    ]
    status_value = "suspect" if suspicions else "clean"
    logger.info(
        "verify request_id=%s status=%s suspicions=%d filtered=%d threshold=%.3f chars=%d",
        request_id,
        status_value,
        len(suspicions),
        filtered,
        threshold,
        len(req.text),
    )
    return VerifyResponse(
        status=status_value,
        suspicions=suspicions,
        request_id=request_id,
        filtered=filtered,
    )


def _verify_vocab():
    """spaCy-vocab voor de buurtoets van het relatiewoordfilter, of ``None``.

    ``None`` betekent: het filter laat niets vallen. Luid, want met de schakelaar
    aan hoort de vocab er in productie te zijn.
    """
    try:
        return get_analyzer().nlp_engine.nlp["nl"].vocab
    except Exception:  # noqa: BLE001 - elke fout hier betekent: niet filteren
        logger.warning("verify: geen spaCy-vocab; relatiewoordfilter laat niets vallen")
        return None


def _manifest_matches(text: str, known_entities: list[KnownEntity] | None):
    if not known_entities:
        return []
    return find_matches(
        text, build_entries([e.model_dump() for e in known_entities])
    )


def _make_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:16]}"


def _spans_to_schema(spans: list[PseudonymizedSpan]) -> Iterable[Span]:
    for s in spans:
        yield Span(
            start=s.start,
            end=s.end,
            type=s.type,
            token=s.token,
            score=s.score,
            recognizer=s.recognizer,
            layer=s.layer,
        )
