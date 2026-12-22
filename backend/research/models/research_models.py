"""Pydantic models: request validation and the response contract."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..utils.text import normalize_ws, strip_control

ClaimType = Literal["fact", "estimate", "interpretation"]
EvidenceStatus = Literal["sufficient", "limited", "insufficient"]
SourceCategory = Literal["un_system", "international_org", "other"]

MAX_QUESTION_CHARS = 1000
MAX_HISTORY_ITEM_CHARS = 4000


# ----------------------------------------------------------------- request

class HistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=MAX_HISTORY_ITEM_CHARS)

    @field_validator("text")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = normalize_ws(strip_control(value))
        if not value:
            raise ValueError("text must not be blank")
        return value


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: Literal["auto", "research", "quick"] = "auto"
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    conversation_history: list[HistoryTurn] = Field(default_factory=list, max_length=20)

    @field_validator("question")
    @classmethod
    def _clean_question(cls, value: str) -> str:
        value = normalize_ws(strip_control(value))
        if len(value) < 3 and value.casefold() not in {"hi", "yo", "👋", "👋🏻", "👋🏽"}:
            raise ValueError("question must contain at least 3 characters")
        return value


# ---------------------------------------------------------------- response

class Finding(BaseModel):
    text: str
    claim_type: ClaimType
    citations: list[str] = []
    evidence_quote: str | None = None
    quote_verified: bool = False


class Statistic(BaseModel):
    label: str
    value: str
    unit: str | None = None
    year: int | None = None
    geography: str | None = None
    claim_type: Literal["fact", "estimate"] = "fact"
    citations: list[str]
    verified_in_source: bool = True          # every number in `value` was found in the cited passages
    is_outdated: bool | None = None          # None = no date known
    evidence_quote: str | None = None
    quote_verified: bool = False


class Recommendation(BaseModel):
    text: str
    origin: Literal["source_stated", "analyst_inference"]
    attributed_to: str | None = None
    official_un_position: bool = False       # true only when a verbatim quote from a UN-system source proves it
    citations: list[str] = []
    evidence_quote: str | None = None
    quote_verified: bool = False


class Section(BaseModel):
    kind: str
    heading: str
    paragraphs: list[str]
    citations: list[str] = []
    claim_type: ClaimType = "interpretation"


class SourceInfo(BaseModel):
    id: str
    title: str
    organisation: str
    url: str
    category: SourceCategory
    published_date: str | None = None
    date_kind: str | None = None
    retrieval: Literal["full_text", "snippet_only"]
    is_outdated: bool | None = None
    used: bool = False
    retrieved_at: str


class Citation(BaseModel):
    id: str
    title: str
    organisation: str
    published_date: str | None = None
    date_kind: str | None = None
    url: str
    category: SourceCategory
    supporting_excerpts: list[str] = []      # verbatim excerpts confirmed to appear in the source
    is_outdated: bool | None = None


class UnreachableSource(BaseModel):
    url: str
    title: str = ""
    reason: str


class ResearchMetadata(BaseModel):
    source_only: bool = False
    request_id: str
    model: str
    search_provider: str
    queries: list[str]
    planned_by: Literal["model", "heuristic_fallback", "direct", "local"]
    evidence_status: EvidenceStatus
    sources_found: int
    sources_retrieved: int
    sources_used: int
    distinct_domains: int
    outdated_sources: int
    unreachable_sources: list[UnreachableSource] = []
    dropped: dict[str, int] = {}
    warnings: list[str] = []
    retrieved_at: str
    duration_ms: int


class AskResponse(BaseModel):
    mode: Literal["research", "quick", "local"] = "research"
    conversation_id: str
    title: str
    answer: str
    summary: str
    findings: list[Finding]
    statistics: list[Statistic]
    recommendations: list[Recommendation]
    sections: list[Section]
    countries_and_regions: list[str]
    sdgs: list[int]
    limitations: list[str]
    related_questions: list[str]
    sources: list[SourceInfo]
    citations: list[Citation]
    research_metadata: ResearchMetadata
