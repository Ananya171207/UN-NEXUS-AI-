"""Retrieves pages and documents and turns them into clean, injection-filtered evidence."""
from __future__ import annotations

import asyncio
import io
import logging
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx

from ..config import Settings
from ..utils.domains import classify_host, host_of, organisation_for_host
from ..utils.evidence import FailedSource, RetrievedSource
from ..utils.security import UnsafeUrlError, assert_public_url
from ..utils.text import (
    clean_untrusted, html_to_page, looks_like_injection, parse_date_string, select_relevant_passages, truncate,
)
from .search_service import SearchHit

log = logging.getLogger(__name__)
USER_AGENT = "UN-Nexus-Research/1.0 (research assistant; +https://example.invalid/un-nexus)"
HTML_TYPES = ("text/html", "application/xhtml")
PDF_PAGES_LIMIT = 15


class FetchFailure(Exception):
    pass


class SourceService:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self._s = settings
        self._http = http

    async def retrieve(self, hits: list[SearchHit], terms: list[str]) -> tuple[list[RetrievedSource], list[FailedSource], int]:
        """Fetch hits concurrently. Returns (sources, failed, injection_passages_dropped).
        Source ids are NOT assigned here; research_service numbers them in rank order."""
        semaphore = asyncio.Semaphore(self._s.fetch_concurrency)

        async def one(hit: SearchHit):
            async with semaphore:
                return await self._retrieve_one(hit, terms)

        results = await asyncio.gather(*(one(h) for h in hits))
        sources, failed, dropped = [], [], 0
        for outcome in results:
            if isinstance(outcome, FailedSource):
                failed.append(outcome)
            else:
                source, n = outcome
                sources.append(source)
                dropped += n
        return sources, failed, dropped

    async def _retrieve_one(self, hit: SearchHit, terms: list[str]):
        host = host_of(hit.url)
        reason = ""
        try:
            raw, content_type, final_url = await asyncio.wait_for(self._download(hit.url), timeout=self._s.fetch_timeout_seconds + 10)
            site_name = ""
            if content_type.startswith("application/pdf") or raw[:5] == b"%PDF-":
                title, published, passages, dropped = await asyncio.to_thread(self._parse_pdf, raw)
                kind = "published" if published else None
            else:
                page = html_to_page(raw)
                title, published, passages, dropped = page.title, page.published_date, page.passages, page.injection_dropped
                kind, site_name = page.date_kind, page.site_name
            chosen = select_relevant_passages(
                passages, terms, max_passages=self._s.max_passages_per_source, max_chars=self._s.max_chars_per_source
            )
            if chosen:
                final_host = host_of(final_url)
                pub = published or parse_date_string(hit.published_date or "")
                return (
                    RetrievedSource(
                        id="", url=final_url, title=truncate(title or hit.title or final_url, 250),
                        organisation=organisation_for_host(final_host) or site_name or final_host,
                        category=classify_host(final_host), published_date=pub,
                        date_kind=kind if published else ("published" if pub else None),
                        retrieval="full_text", passages=chosen, retrieved_at=_now(),
                    ),
                    dropped,
                )
            reason = "the page had no readable text"
        except (FetchFailure, UnsafeUrlError) as exc:
            reason = str(exc)
        except asyncio.TimeoutError:
            reason = "the request timed out"
        except Exception as exc:  # parsing problems must not abort the whole research request
            log.warning("Unexpected error reading %s: %s", host, type(exc).__name__)
            reason = "the document could not be read"

        # Fall back to the search provider's snippet, clearly labelled as such.
        snippet = clean_untrusted(hit.snippet)
        if len(snippet) >= 80 and not looks_like_injection(snippet):
            return (
                RetrievedSource(
                    id="", url=hit.url, title=truncate(clean_untrusted(hit.title) or hit.url, 250),
                    organisation=organisation_for_host(host) or host, category=classify_host(host),
                    published_date=parse_date_string(hit.published_date or "") if hit.published_date else None,
                    date_kind="published" if hit.published_date else None, retrieval="snippet_only",
                    passages=[snippet], retrieved_at=_now(),
                ),
                0,
            )
        return FailedSource(url=hit.url, title=clean_untrusted(hit.title), reason=reason or "unavailable")

    async def _download(self, url: str) -> tuple[bytes, str, str]:
        current = url
        for _ in range(self._s.fetch_max_redirects + 1):
            await assert_public_url(current, skip_dns_checks=self._s.fetch_allow_private_hosts)
            async with self._http.stream(
                "GET", current, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9"},
                timeout=httpx.Timeout(self._s.fetch_timeout_seconds), follow_redirects=False,
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise FetchFailure("redirect without a location")
                    current = urljoin(current, location)
                    continue
                if response.status_code >= 400:
                    raise FetchFailure(f"the site answered HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if not (content_type.startswith(HTML_TYPES) or content_type == "application/pdf" or content_type == ""):
                    raise FetchFailure(f"unsupported content type ({content_type})")
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > self._s.fetch_max_bytes:
                        raise FetchFailure("the document is too large")
                    chunks.append(chunk)
                return b"".join(chunks), content_type, current
        raise FetchFailure("too many redirects")

    @staticmethod
    def _parse_pdf(raw: bytes) -> tuple[str, str | None, list[str], int]:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - depends on installation
            raise FetchFailure("PDF support is not installed (pip install pypdf)") from exc
        try:
            reader = PdfReader(io.BytesIO(raw))
            meta = reader.metadata
            title = clean_untrusted(str(meta.title)) if meta and meta.title else ""
            created = meta.creation_date if meta else None
            published = created.date().isoformat() if created else None
            if published:
                published = parse_date_string(published)
            texts = []
            for page in reader.pages[:PDF_PAGES_LIMIT]:
                texts.append(page.extract_text() or "")
        except Exception as exc:
            raise FetchFailure("the PDF could not be read") from exc

        from ..utils.text import group_blocks, neutralize_markup, normalize_ws, strip_control

        blocks, dropped = [], 0
        for text in texts:
            for paragraph in text.split("\n\n"):
                clean = normalize_ws(strip_control(paragraph))
                if len(clean) < 40:
                    continue
                if looks_like_injection(clean):
                    dropped += 1
                    continue
                blocks.append((neutralize_markup(clean), False))
        return title, published, group_blocks(blocks), dropped


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
