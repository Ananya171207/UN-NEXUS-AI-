from __future__ import annotations

import logging

from fastapi import APIRouter, Request

from ..errors import BusyError, RateLimitedError
from ..models.research_models import MAX_HISTORY_ITEM_CHARS, MAX_QUESTION_CHARS, AskRequest, AskResponse
from ..utils.domains import (
    CATEGORY_INTL, CATEGORY_UN, INTERNATIONAL_ORG_DOMAINS, PRIORITY_DOMAINS, UN_SYSTEM_DOMAINS,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/research", tags=["research"])


def _client_key(request: Request) -> str:
    if request.app.state.settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest, request: Request) -> AskResponse:
    state = request.app.state
    settings = state.settings

    allowed, retry_after = state.limiter.check(_client_key(request))
    if not allowed:
        raise RateLimitedError(
            f"Too many research requests. Please wait {retry_after} seconds before asking again.", retry_after=retry_after
        )
    if state.active_requests >= settings.max_concurrent_research:
        raise BusyError("The research service is busy with other requests. Please try again in a moment.", retry_after=5)

    state.active_requests += 1
    try:
        return await state.research.ask(body, request.state.request_id)
    finally:
        state.active_requests -= 1


@router.get("/status")
async def status(request: Request) -> dict:
    """Readiness. 'configured' means the required keys are present; the keys themselves are never returned,
    and no paid external call is made here."""
    state = request.app.state
    s = state.settings
    problems = state.research.missing_configuration()
    return {
        "ready": not problems,
        "mode": "live" if not problems else ("quick" if state.research.ai.configured else "local"),
        "local_answers": True,
        "ai": {"provider": state.research.ai.provider, "model": state.research.ai.model, "configured": state.research.ai.configured},
        "search": {"provider": s.search_provider, "configured": state.research.search.configured},
        "problems": problems,
        "missing": s.missing_env_vars(),
        "limits": {
            "max_question_chars": MAX_QUESTION_CHARS,
            "max_history_item_chars": MAX_HISTORY_ITEM_CHARS,
            "max_history_turns": s.max_history_turns,
            "rate_limit": f"{s.rate_limit_requests} requests per {s.rate_limit_window_seconds}s per client",
            "max_sources_per_answer": s.max_sources_to_fetch,
            "max_search_queries": s.max_search_queries,
            "max_evidence_chars": s.max_evidence_chars,
            "max_output_tokens": s.groq_max_tokens if s.ai_provider == "groq" else s.anthropic_max_tokens,
            "provider_retries": s.groq_max_retries if s.ai_provider == "groq" else s.anthropic_max_retries,
            "outdated_after_years": s.outdated_after_years,
        },
        "note": "'configured' means keys are present. Connectivity and key validity are confirmed on the first research request.",
    }


@router.get("/sources")
async def sources() -> dict:
    """The authoritative domains searched first."""
    def rows(table: dict[str, str], category: str) -> list[dict]:
        return [{"domain": d, "organisation": n, "category": category, "priority_search": d in PRIORITY_DOMAINS} for d, n in table.items()]

    return {
        "priority_sources": rows(UN_SYSTEM_DOMAINS, CATEGORY_UN) + rows(INTERNATIONAL_ORG_DOMAINS, CATEGORY_INTL),
        "policy": (
            "Searches target these domains first. The open web is used only when too few results are found, and such sources are "
            "labelled as external. Source text is read by the platform and every citation resolves to a page that was actually retrieved."
        ),
    }
