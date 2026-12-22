"""The research pipeline:

question -> plan (AI) -> search (provider) -> retrieve pages -> extract evidence
         -> synthesise (AI, grounded in evidence) -> validate citations -> response

If no evidence can be retrieved the service says so; it never falls back to answering from the model's memory."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date, datetime, timezone

from ..config import Settings
from ..errors import ConfigurationError, InvalidAIResponseError, ResearchTimeoutError, RateLimitedError, UpstreamError
from ..models.research_models import AskRequest, AskResponse, ResearchMetadata, SourceInfo, UnreachableSource
from ..utils.citations import build_citations, is_source_outdated, marker_ids, process_synthesis, worse_status
from ..utils.domains import CATEGORY_UN, host_of, registered_domain
from ..utils.evidence import FailedSource, RetrievedSource
from ..utils.formatting import compose_answer
from ..utils.history import sanitize_history
from ..utils.text import tokenize, truncate, looks_like_injection, clean_untrusted
from .ai_service import AIService, ResearchPlan
from .conversation_store import ConversationStore
from .quick import local_reply, simple_question
from .search_service import SearchService
from .source_service import SourceService

log = logging.getLogger(__name__)

NO_SOURCES_SUMMARY = (
    "No usable sources were found for this question, so no research answer was generated. Web research answers only "
    "from retrieved sources and does not fall back to the language model's background knowledge."
)
UNREADABLE_SUMMARY = (
    "Sources were found but none of them could be read, so no research answer was generated. Web research answers only "
    "from retrieved sources and does not fall back to the language model's background knowledge."
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def fit_evidence_budget(sources: list[RetrievedSource], max_chars: int) -> list[RetrievedSource]:
    """Allocate whole passages across sources before adding more from the same page."""
    remaining = max_chars
    selected = [[] for _ in sources]
    for j in range(max((len(src.passages) for src in sources), default=0)):
        for i, src in enumerate(sources):
            if j < len(src.passages) and len(src.passages[j]) <= remaining:
                selected[i].append(src.passages[j])
                remaining -= len(src.passages[j])
    kept = []
    for src, passages in zip(sources, selected):
        if passages:
            src.passages = passages
            kept.append(src)
    return kept


def source_digest(question, sources, explanation):
    """Pick short passages directly from retrieved pages. Never use an invalid generation."""
    terms = set(tokenize(question))
    for synonyms in ({"child", "children"}, {"mortality", "death"},
                     {"sdg", "sustainable", "development"}, {"poverty", "poor"}):
        if terms & synonyms:
            terms.update(synonyms)
    snippets = []
    seen = set()
    for src in sources:
        if src.url in seen:
            continue
        choices = []
        for passage in src.passages:
            if looks_like_injection(passage):
                continue
            for sentence in re.split(r"(?<=[.!?])\s+", clean_untrusted(passage)):
                if len(sentence) < 30 or re.search(r"\[S[0-9]+", sentence):
                    continue
                words = sentence.split()
                hits = len(terms.intersection(tokenize(" ".join(words[:25]))))
                if terms and not hits:
                    continue
                excerpt = " ".join(words[:25])
                if len(excerpt) < 350:
                    choices.append((hits, len(words) <= 25, excerpt, len(words)>25))
        if not choices:
            continue
        _, _, excerpt, cut = max(choices, key=lambda item: item[:2])
        seen.add(src.url)
        snippets.append({"text": "“" + excerpt + ("…" if cut else "") + "” [" + src.id + "]",
                         "claim_type": "fact", "citations": [src.id], "evidence_quote": excerpt})
        if len(snippets) == 3:
            break
    return {"title": "Source excerpts" if snippets else "Retrieved sources",
            "summary": explanation + (" Here are relevant passages from the search." if snippets
                        else " Open the retrieved sources below to review the evidence."),
            "evidence_status": "limited" if snippets else "insufficient",
            "findings": snippets, "limitations": ["Excerpts may lack context. Check the original publication."]}


class ResearchService:
    def __init__(self, settings: Settings, ai: AIService, search: SearchService, sources: SourceService, store: ConversationStore) -> None:
        self._s = settings
        self.ai = ai
        self.search = search
        self.sources = sources
        self.store = store

    # ------------------------------------------------------------ status
    def missing_configuration(self) -> list[str]:
        return self._s.config_problems()

    def ensure_configured(self) -> None:
        problems = self._s.config_problems()
        if problems:
            raise ConfigurationError(
                "The research service is not configured: " + "; ".join(problems) +
                ". Copy backend/.env.example to backend/.env, set the values, and restart the backend.",
                details={"missing": self._s.missing_env_vars()},
            )

    # --------------------------------------------------------------- ask
    async def ask(self, request: AskRequest, request_id: str) -> AskResponse:
        try:
            return await asyncio.wait_for(self._run(request, request_id), timeout=self._s.research_timeout_seconds)
        except asyncio.TimeoutError as exc:
            raise ResearchTimeoutError("The research request took too long and was stopped. Try a narrower question.") from exc

    async def _run(self, request: AskRequest, request_id: str) -> AskResponse:
        started = time.monotonic()
        today = _now().date()
        question = request.question

        # 1. Conversation context: server-held history is trusted; client history is validated and limited.
        stored = self.store.get(request.conversation_id)
        history = stored if stored is not None else sanitize_history(
            [t.model_dump() for t in request.conversation_history], self._s.max_history_turns
        )
        known_conversation = request.conversation_id if stored is not None else None

        # Local replies never consume provider quota. Explicit research always uses sources.
        local = local_reply(question) if request.mode != "research" else None
        direct = request.mode == "quick" or (request.mode == "auto" and simple_question(question))
        if local or (direct and (self.ai.configured or request.mode == "quick")):
            text = local or await self.ai.quick_answer(question, history)
            cid = self.store.save(known_conversation, history, question, truncate(text, 1500))
            meta = ResearchMetadata(
                request_id=request_id, model="local" if local else self.ai.model,
                search_provider="none", queries=[], planned_by="local" if local else "direct",
                evidence_status="insufficient", sources_found=0, sources_retrieved=0, sources_used=0,
                distinct_domains=0, outdated_sources=0, retrieved_at=_now().replace(microsecond=0).isoformat(),
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            return AskResponse(
                mode="local" if local else "quick", conversation_id=cid, title="Quick answer",
                answer=text, summary=text, findings=[], statistics=[], sections=[], recommendations=[],
                countries_and_regions=[], sdgs=[], limitations=[], related_questions=[], sources=[],
                citations=[], research_metadata=meta,
            )

        self.ensure_configured()
        # 2-3. Analyse the question and plan searches.
        plan = await self.ai.plan(question, history)
        queries = list(dict.fromkeys(plan.queries))[: self._s.max_search_queries]
        terms = tokenize(" ".join([plan.standalone_question, question, *queries]))
        log.info("[%s] planned %d queries (%s)", request_id, len(queries), plan.planned_by)

        # 4. Search. Provider failures propagate as clear errors; zero results is handled below.
        outcome = await self.search.search_all(queries)

        # 5-6. Retrieve pages and extract evidence.
        retrieved: list[RetrievedSource] = []
        failed: list[FailedSource] = []
        injection_dropped = 0
        if outcome.hits:
            retrieved, failed, injection_dropped = await self.sources.retrieve(outcome.hits, terms)
        retrieved = fit_evidence_budget(retrieved, self._s.max_evidence_chars)
        for i, src in enumerate(retrieved, 1):
            src.id = f"S{i}"
        by_id = {s.id: s for s in retrieved}
        log.info("[%s] found=%d retrieved=%d failed=%d", request_id, outcome.total_found, len(retrieved), len(failed))

        warnings = list(outcome.warnings)
        if not retrieved:
            summary = UNREADABLE_SUMMARY if outcome.hits else NO_SOURCES_SUMMARY
            return self._insufficient(request, request_id, plan, queries, outcome.total_found, failed, warnings, summary, history, known_conversation, started)

        # 7-8. Synthesise with the selected provider, grounded in the evidence. One retry if the output is unusable.
        result, dropped = None, {}
        source_only = False
        reason = "The AI report did not pass validation."
        for attempt in (1, 2):
            try:
                raw = await self.ai.synthesize(question, history, retrieved, today, compact=attempt == 2)
                checked, dropped = process_synthesis(raw, by_id, today=today, max_age_years=self._s.outdated_after_years)
                if checked["evidence_status"] != "insufficient" and not checked["used_source_ids"]:
                    raise ValueError("No valid source references")
                if self.ai.provider == "groq" and checked["evidence_status"] != "insufficient":
                    if not marker_ids(checked["summary"]):
                        raise ValueError("Summary missing valid source references")
                result = checked
                break
            except RateLimitedError as exc:
                if self.ai.provider != "groq":
                    raise
                reason = exc.message
                break
            except (InvalidAIResponseError, ValueError) as exc:
                log.warning("[%s] unusable model output (attempt %d): %s", request_id, attempt, exc)
            except UpstreamError as exc:
                if attempt == 1 or self.ai.provider != "groq" or exc.code not in {"ai_timeout", "ai_overloaded", "ai_unreachable"}:
                    raise
                reason = "The AI service was unavailable after the search."
                break
        if result is None:
            source_only = True
            result, dropped = process_synthesis(
                source_digest(plan.standalone_question, retrieved, reason), by_id,
                today=today, max_age_years=self._s.outdated_after_years)


        # 9. Citations come from retrieval metadata only.
        citations = build_citations(result["used_source_ids"], by_id, result["supporting_excerpts"], today=today, max_age=self._s.outdated_after_years)
        limitations = self._limitations(result, retrieved, failed, citations, dropped, injection_dropped, warnings, today)

        status = result["evidence_status"]
        if not any(s.retrieval == "full_text" for s in retrieved) or len(retrieved) < 2:
            status = worse_status(status, "limited")
        if not (result["findings"] or result["statistics"] or result["sections"]):
            status = "insufficient"

        used = set(result["used_source_ids"])
        source_infos = [
            SourceInfo(
                id=s.id, title=s.title, organisation=s.organisation, url=s.url, category=s.category, published_date=s.published_date,
                date_kind=s.date_kind, retrieval=s.retrieval, is_outdated=is_source_outdated(s, today, self._s.outdated_after_years),
                used=s.id in used, retrieved_at=s.retrieved_at,
            )
            for s in retrieved
        ]
        answer = compose_answer({**result, "limitations": limitations}, citations)
        conversation_id = self.store.save(known_conversation, history, question, truncate(result["summary"], 1500))

        metadata = ResearchMetadata(
            source_only=source_only,
            request_id=request_id, model=self.ai.model, search_provider=self.search.provider, queries=queries,
            planned_by=plan.planned_by, evidence_status=status, sources_found=outcome.total_found, sources_retrieved=len(retrieved),
            sources_used=len(used), distinct_domains=len({registered_domain(host_of(s.url)) for s in retrieved}),
            outdated_sources=sum(1 for s in source_infos if s.is_outdated), dropped={k: v for k, v in dropped.items() if v},
            unreachable_sources=[UnreachableSource(url=f.url, title=f.title, reason=f.reason) for f in failed], warnings=warnings,
            retrieved_at=_now().replace(microsecond=0).isoformat(), duration_ms=int((time.monotonic() - started) * 1000),
        )
        return AskResponse(
            conversation_id=conversation_id, title=result["title"], answer=answer, summary=result["summary"],
            findings=result["findings"], statistics=result["statistics"], recommendations=result["recommendations"],
            sections=result["sections"], countries_and_regions=result["countries_and_regions"], sdgs=result["sdgs"],
            limitations=limitations, related_questions=result["related_questions"], sources=source_infos, citations=citations,
            research_metadata=metadata,
        )

    # ----------------------------------------------------------- helpers
    def _limitations(self, result, retrieved, failed, citations, dropped, injection_dropped, warnings, today: date) -> list[str]:
        notes = list(result["limitations"])
        if failed:
            hosts = ", ".join(sorted({host_of(f.url) for f in failed})[:5])
            notes.append(f"{len(failed)} source(s) could not be accessed and were not used ({hosts}).")
        snippet_only = [s.id for s in retrieved if s.retrieval == "snippet_only"]
        if snippet_only:
            notes.append(f"Only a search-result excerpt, not the full page, was available for: {', '.join(snippet_only)}.")
        outdated = [c["id"] for c in citations if c["is_outdated"]]
        if outdated:
            notes.append(f"Cited sources older than {self._s.outdated_after_years} years (data may be outdated): {', '.join(outdated)}.")
        undated = [c["id"] for c in citations if c["published_date"] is None]
        if undated:
            notes.append(f"No publication date could be determined for: {', '.join(undated)}.")
        if not any(s.category == CATEGORY_UN for s in retrieved):
            notes.append("None of the retrieved sources is from the UN system; treat the findings as independent analysis, not UN positions.")
        removed = sum(dropped.get(k, 0) for k in ("unsupported_findings", "unsupported_statistics", "unsupported_sections"))
        if removed:
            notes.append(f"{removed} statement(s) generated by the model were removed because they could not be matched to a retrieved source.")
        if injection_dropped:
            notes.append(f"{injection_dropped} passage(s) from retrieved pages were excluded because they looked like instructions aimed at AI systems.")
        notes.extend(warnings)
        return list(dict.fromkeys(notes))

    def _insufficient(self, request, request_id, plan: ResearchPlan, queries, found, failed, warnings, summary, history, known_conversation, started) -> AskResponse:
        limitations = [summary]
        if failed:
            limitations.append(f"{len(failed)} source(s) could not be accessed: " + "; ".join(f"{host_of(f.url)} ({f.reason})" for f in failed[:5]) + ".")
        limitations.append("Try rephrasing the question, naming a country, SDG or organisation, or asking about a narrower topic.")
        conversation_id = self.store.save(known_conversation, history, request.question, truncate(summary, 1500))
        metadata = ResearchMetadata(
            request_id=request_id, model=self.ai.model, search_provider=self.search.provider, queries=queries, planned_by=plan.planned_by,
            evidence_status="insufficient", sources_found=found, sources_retrieved=0, sources_used=0, distinct_domains=0, outdated_sources=0,
            unreachable_sources=[UnreachableSource(url=f.url, title=f.title, reason=f.reason) for f in failed], warnings=warnings,
            retrieved_at=_now().replace(microsecond=0).isoformat(), duration_ms=int((time.monotonic() - started) * 1000),
        )
        return AskResponse(
            conversation_id=conversation_id, title="Insufficient evidence", answer="\n".join(limitations), summary=summary,
            findings=[], statistics=[], recommendations=[], sections=[], countries_and_regions=[], sdgs=[], limitations=limitations,
            related_questions=[], sources=[], citations=[], research_metadata=metadata,
        )
