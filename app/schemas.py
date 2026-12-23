"""
Pydantic v2 request/response models: the public contract of the service.
Callers depend on these field shapes; a breaking change needs a new version.
"""

from typing import Annotated

from pydantic import BaseModel, Field


class Context(BaseModel):
    source: str | None = None
    ref_id: str | None = None
    tenant_id: str | None = None


class KnownEntity(BaseModel):
    """One real-world entity the caller already knows is PII, plus every
    alias it may appear under. All aliases share one token, derived from
    ``canonical`` (defaulting to the first alias)."""

    type: Annotated[str, Field(min_length=1, max_length=64)]
    values: Annotated[list[str], Field(min_length=1, max_length=200)]
    canonical: str | None = None


class Span(BaseModel):
    start: int
    end: int
    type: str
    token: str | None = None
    score: float | None = None
    recognizer: str | None = None
    layer: str | None = None


class PseudonymizeRequest(BaseModel):
    text: Annotated[str, Field(min_length=0, max_length=200_000)]
    vault_id: Annotated[str, Field(min_length=1, max_length=128)]
    context: Context | None = None
    entity_types: list[str] | None = None
    excluded_entity_types: list[str] | None = None
    known_entities: Annotated[list[KnownEntity], Field(max_length=500)] | None = None


class PseudonymizeResponse(BaseModel):
    redacted_text: str
    spans: list[Span]
    vault_id: str
    request_id: str


class DepseudonymizeRequest(BaseModel):
    text: Annotated[str, Field(min_length=0, max_length=200_000)]
    vault_id: Annotated[str, Field(min_length=1, max_length=128)]


class DepseudonymizeResponse(BaseModel):
    restored_text: str


class AnalyzeRequest(BaseModel):
    text: Annotated[str, Field(min_length=0, max_length=200_000)]
    entity_types: list[str] | None = None
    excluded_entity_types: list[str] | None = None
    known_entities: Annotated[list[KnownEntity], Field(max_length=500)] | None = None


class AnalyzeResponse(BaseModel):
    spans: list[Span]


class VerifyRequest(BaseModel):
    """Already-redacted text for an independent residual-PII scan."""

    text: Annotated[str, Field(min_length=0, max_length=200_000)]


class Suspicion(BaseModel):
    """One residual leak candidate — offsets only (caller has the text)."""

    start: int
    end: int
    type: str
    score: float


class VerifyResponse(BaseModel):
    status: str  # "clean" | "suspect"
    suspicions: list[Suspicion]
    request_id: str
    filtered: int = 0  # vermoedens die het relatiewoordfilter liet vallen
