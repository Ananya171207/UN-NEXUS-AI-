
"""Search provider integration (Tavily) and result ranking."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import httpx

from ..config import SUPPORTED_SEARCH_PROVIDERS, Settings
from ..errors import ConfigurationError, UpstreamError
from ..utils.domains import (
    PRIORITY_DOMAINS,
    authority_score,
    canonical_url,
    host_of,
    registered_domain,
)

log = logging.getLogger(__name__)
TAVILY_URL = "https://api.tavily.com/search"

@dataclass
class SearchHit:
    url: str
    title: str
    snippet: str
    score: float = 0.0
    published_date: str | None = None
    priority_pass: bool = False

    @property
    def rank(self) -> float:
        host = host_of(self.url)
        return (
            0.55 * self.score
            + 0.35 * authority_score(host)
            + (0.1 if self.priority_pass else 0.0)
            + (0.05 if self.published_date else 0.0)
        )

@dataclass
class SearchOutcome:
    hits: list[SearchHit] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    total_found: int = 0

def select_hits(
    hits: list[SearchHit],
    *,
    limit: int,
    per_domain: int,
) -> list[SearchHit]:
    """Deduplicate, rank, and prefer distinct domains before selecting repeat domains."""
    if limit <= 0 or per_domain <= 0:
        return []

    best: dict[str, SearchHit] = {}

    for hit in hits:
        key = canonical_url(hit.url)

        if key not in best or hit.rank > best[key].rank:
            best[key] = hit

    ranked = sorted(best.values(), key=lambda h: -h.rank)

    chosen: list[SearchHit] = []
    per_host: dict[str, int] = {}

    # First pass: choose the best source from each distinct domain.
    for hit in ranked:
        domain = registered_domain(host_of(hit.url))

        if domain in per_host:
            continue

        chosen.append(hit)
        per_host[domain] = 1

        if len(chosen) >= limit:
            return chosen

    # Second pass: fill remaining slots, respecting the per-domain cap.
    for hit in ranked:
        if hit in chosen:
            continue

        domain = registered_domain(host_of(hit.url))

        if per_host.get(domain, 0) >= per_domain:
            continue

        chosen.append(hit)
        per_host[domain] = per_host.get(domain, 0) + 1

        if len(chosen) >= limit:
            break

    return chosen

class SearchService:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self._s = settings
        self._http = http

    @property
    def provider(self) -> str:
        return self._s.search_provider.lower()

    @property
    def configured(self) -> bool:
        return (
            bool(self._s.search_key())
            and self.provider in SUPPORTED_SEARCH_PROVIDERS
        )

    def ensure_configured(self) -> None:
        if not self._s.search_key():
            raise ConfigurationError(
                "Search is not configured: SEARCH_API_KEY is not set in backend/.env."
            )

        if self.provider not in SUPPORTED_SEARCH_PROVIDERS:
            raise ConfigurationError(
                f"SEARCH_PROVIDER '{self._s.search_provider}' is not supported. "
                f"Supported: {', '.join(SUPPORTED_SEARCH_PROVIDERS)}."
            )

    async def search_all(self, queries: list[str]) -> SearchOutcome:
        """Search priority UN domains first and widen when results lack quantity or domain diversity."""
        self.ensure_configured()

        outcome = SearchOutcome()
        errors: list[UpstreamError] = []

        async def one(query: str) -> list[SearchHit]:
            # First search authoritative priority domains.
            hits = await self._tavily(query, PRIORITY_DOMAINS)

            for hit in hits:
                hit.priority_pass = True

            # Count distinct registered domains, not just individual URLs.
            priority_domains = {
                registered_domain(host_of(hit.url))
                for hit in hits
            }

            # Widen the search if there are too few results OR too little
            # domain diversity in the priority results.
            needs_wider_search = (
                len(hits) < self._s.min_priority_results
                or len(priority_domains) < 2
            )

            if needs_wider_search:
                try:
                    hits += await self._tavily(query, None)

                except UpstreamError as exc:
                    outcome.warnings.append(
                        "The wider web search failed "
                        f"({exc.code}); only UN-system results are used for one query."
                    )

            return hits

        results = await asyncio.gather(
            *(one(query) for query in queries),
            return_exceptions=True,
        )

        collected: list[SearchHit] = []

        for query, result in zip(queries, results):
            if isinstance(result, UpstreamError):
                errors.append(result)
                outcome.warnings.append(
                    f"Search failed for one query ({result.code})."
                )

            elif isinstance(result, BaseException):
                raise result

            else:
                collected.extend(result)

        if errors and len(errors) == len(queries):
            raise errors[0]

        outcome.total_found = len({
            canonical_url(hit.url)
            for hit in collected
        })

        outcome.hits = select_hits(
            collected,
            limit=self._s.max_sources_to_fetch,
            per_domain=self._s.max_sources_per_domain,
        )

        return outcome

    async def _tavily(
        self,
        query: str,
        include_domains: list[str] | None,
    ) -> list[SearchHit]:
        payload: dict = {
            "query": query[:400],
            "search_depth": self._s.search_depth,
            "max_results": self._s.search_results_per_query,
            "include_answer": False,
            "include_raw_content": False,
        }

        if include_domains:
            payload["include_domains"] = include_domains

        headers = {
            "Authorization": f"Bearer {self._s.search_key()}",
            "Content-Type": "application/json",
        }

        response: httpx.Response | None = None

        for attempt in (1, 2):
            try:
                response = await self._http.post(
                    TAVILY_URL,
                    json=payload,
                    headers=headers,
                    timeout=self._s.search_timeout_seconds,
                )

            except httpx.TimeoutException as exc:
                if attempt == 2:
                    raise UpstreamError(
                        "The search provider timed out.",
                        code="search_timeout",
                        status_code=504,
                    ) from exc

                await asyncio.sleep(0.5)
                continue

            except httpx.HTTPError as exc:
                if attempt == 2:
                    raise UpstreamError(
                        "The search provider could not be reached.",
                        code="search_unreachable",
                        status_code=503,
                    ) from exc

                await asyncio.sleep(0.5)
                continue

            if response.status_code >= 500 and attempt == 1:
                await asyncio.sleep(0.5)
                continue

            break

        assert response is not None

        status = response.status_code

        if status in (401, 403):
            raise UpstreamError(
                "The search provider rejected SEARCH_API_KEY. Check that the key is valid.",
                code="search_auth_failed",
                status_code=502,
            )

        if status in (429, 432, 433):
            raise UpstreamError(
                "The search provider rate limit or usage quota was reached. Try again later or check your plan.",
                code="search_rate_limited",
                status_code=429,
            )

        if status >= 400:
            log.warning("Search provider returned HTTP %s", status)

            raise UpstreamError(
                f"The search provider returned an error (HTTP {status}).",
                code="search_error",
                status_code=502,
            )

        try:
            items = response.json()["results"]

            if not isinstance(items, list):
                raise TypeError

        except (ValueError, KeyError, TypeError) as exc:
            raise UpstreamError(
                "The search provider returned an unreadable response.",
                code="search_invalid_response",
                status_code=502,
            ) from exc

        hits: list[SearchHit] = []

        for item in items:
            if not isinstance(item, dict):
                continue

            url = item.get("url")

            if not isinstance(url, str) or not url.lower().startswith("https://"):
                continue

            score = item.get("score")

            hits.append(
                SearchHit(
                    url=url,
                    title=str(item.get("title") or "")[:300],
                    snippet=str(item.get("content") or "")[:2000],
                    score=(
                        float(score)
                        if isinstance(score, (int, float))
                        else 0.0
                    ),
                    published_date=(
                        item.get("published_date")
                        if isinstance(item.get("published_date"), str)
                        else None
                    ),
                )
            )

        return hits