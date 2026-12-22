"""Fetching and normalising articles from UN News (RSS) and GDELT (DOC API).

Design rules:
  * A failing source must never break the feed. UN News keeps working when
    GDELT is rate-limited, and vice versa.
  * GDELT is never retried while it is rate-limited (circuit breaker).
  * Successful results are cached; a failing source falls back to its last
    good result ("stale") instead of returning nothing.
  * Dates are normalised to ISO-8601 UTC (e.g. 2026-11-08T10:15:00Z).

Every article is a plain dict:
    title, description, url, published, source, domain, source_country, topics

`source_country` is the country of the *publisher* (GDELT's `sourcecountry`).
It says nothing about where an event happened and must never be used as an
event location.
"""
from __future__ import annotations

import html
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

import requests

from app.config import settings
from app.services.cache import MISSING, TTLCache

logger = logging.getLogger(__name__)

UN_NEWS_FEED = "https://news.un.org/feed/subscribe/en/news/all/rss.xml"
UN_TOPICS = ("peace-and-security", "humanitarian-aid", "health")
UN_TOPIC_URL = "https://news.un.org/feed/subscribe/en/news/topic/{}/feed/rss.xml"
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
# GDELT requires OR-terms to be wrapped in parentheses. English only, because the
# rule-based classifier reads English. (Not yet verified against live GDELT.)
GDELT_QUERY = (
    "(conflict OR humanitarian OR climate OR health OR economy OR famine "
    "OR refugees OR sanctions OR election) sourcelang:english"
)
GDELT_MAX_RECORDS = 250
MAX_COOLDOWN_SECONDS = 3600

_cache = TTLCache()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sources")


@contextmanager
def _try_lock(lock: threading.Lock, timeout: float = 0.0):
    """Yield True if the lock was taken within `timeout` seconds (0 = don't wait)."""
    acquired = lock.acquire(timeout=timeout) if timeout > 0 else lock.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


def _monotonic() -> float:  # wrapped so tests can control time
    return time.monotonic()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Per-source health state (powers GET /api/events/status and the breaker)
# ---------------------------------------------------------------------------
class _SourceState:
    def __init__(self, label: str):
        self.label = label
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.status = "never_fetched"  # never_fetched | ok | error | rate_limited
        self.last_attempt: str | None = None
        self.last_success: str | None = None
        self.last_error: str | None = None
        self.article_count = 0
        self.active_feeds: list[str] = []
        self.cooldown_until = 0.0

    def cooldown_remaining(self) -> int:
        return max(0, int(round(self.cooldown_until - _monotonic())))


_un_state = _SourceState("UN News")
_gdelt_state = _SourceState("GDELT")
_press_state = _SourceState("UN Press")
PRESS_FEED = "https://press.un.org/en/rss.xml"
ARCHIVE = Path(__file__).resolve().parents[1] / "data/news_snapshot.json"
_saved_state = _SourceState("Saved UN News")
_bbc_state = _SourceState("BBC World")
_aj_state = _SourceState("Al Jazeera")
_last_state = _SourceState("Saved feed")
BBC_FEED = "https://feeds.bbci.co.uk/news/world/rss.xml"
AJ_FEED = "https://www.aljazeera.com/xml/rss/all.xml"
HISTORY = ARCHIVE.with_name("last_news.sqlite3")
_extra_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="news-backup")


def _record_success(state: _SourceState, count: int) -> None:
    state.status = "ok"
    state.last_success = _utc_now_iso()
    state.last_error = None
    state.article_count = count
    state.cooldown_until = 0.0


def _record_failure(state: _SourceState, status: str, error: object, cooldown: int) -> None:
    state.status = status
    state.last_error = str(error)
    state.cooldown_until = _monotonic() + min(max(cooldown, 0), MAX_COOLDOWN_SECONDS)
    logger.warning(
        "%s unavailable (%s: %s). Not retrying for %ss.",
        state.label, status, error, int(state.cooldown_until - _monotonic()),
    )


def get_source_status() -> list[dict]:
    """Snapshot of each source's health, for monitoring and the frontend."""
    return [
        {
            "source": state.label,
            "status": state.status,
            "lastAttempt": state.last_attempt,
            "lastSuccess": state.last_success,
            "lastError": state.last_error,
            "articleCount": state.article_count,
            "activeFeeds": list(state.active_feeds),
            "cooldownRemainingSeconds": state.cooldown_remaining(),
        }
        for state in (_un_state, _gdelt_state, _bbc_state, _aj_state, _press_state, _last_state, _saved_state)
        if state is _un_state or state is _gdelt_state or state.last_attempt
    ]


def reset_state() -> None:
    """Forget caches and breaker state (used by tests)."""
    _cache.clear()
    _un_state.reset()
    _gdelt_state.reset()
    _press_state.reset()
    _saved_state.reset()
    _last_state.reset()
    _bbc_state.reset()
    _aj_state.reset()


def _stale_or_empty(key: str) -> list[dict]:
    value = _cache.get_stale(key)
    return [] if value is MISSING else value


# ---------------------------------------------------------------------------
# Text and date helpers
# ---------------------------------------------------------------------------
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def clean_text(value: object) -> str:
    """Strip HTML tags and entities, collapse whitespace."""
    if not value:
        return ""
    text = _TAG_RE.sub(" ", str(value))
    return _SPACE_RE.sub(" ", html.unescape(text)).strip()


def parse_datetime(value: object) -> str | None:
    """Parse RFC-822 (UN News), GDELT (20261108T101500Z) or ISO-8601 into ISO UTC.

    Returns None when the value is missing or unparseable. Never guesses.
    """
    if not value:
        return None
    raw = str(value).strip()
    parsed: datetime | None = None
    try:
        parsed = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    if parsed is None:
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# UN News
# ---------------------------------------------------------------------------
def _parse_feed(content: bytes) -> list:
    import feedparser  # imported here so the helpers above are testable without it

    return list(feedparser.parse(content).entries)


def entry_to_article(entry) -> dict | None:
    """Convert one feedparser entry (or a dict shaped like one) to an article."""
    url = (entry.get("link") or "").strip()
    title = clean_text(entry.get("title"))
    if not title or not url:
        return None
    topics = [
        clean_text(tag.get("term"))
        for tag in (entry.get("tags") or [])
        if tag.get("term")
    ]
    return {
        "title": title,
        "description": clean_text(entry.get("summary")),
        "url": url,
        "published": parse_datetime(entry.get("published") or entry.get("updated")),
        "source": "UN News",
        "domain": urlsplit(url).netloc.lower() or None,
        "source_country": None,
        "topics": [t for t in topics if t],
    }


def _read_un_response(response) -> list[dict]:
    response.raise_for_status()
    rows = (entry_to_article(e) for e in _parse_feed(response.content))
    return [row for row in rows if row and row["published"] and
            urlsplit(row["url"]).scheme in ("http", "https")]


# Independent pool avoids a nested wait on the two main feed workers.
_topic_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="un-topics")


def _read_topic(topic: str) -> list[dict]:
    response = requests.get(
        UN_TOPIC_URL.format(topic),
        headers={"User-Agent": settings.user_agent},
        timeout=min(7, settings.un_news_timeout),
    )
    return _read_un_response(response)


def _un_topic_articles() -> tuple[list[dict], list[str]]:
    jobs = {topic: _topic_pool.submit(_read_topic, topic) for topic in UN_TOPICS}
    done, pending = wait(jobs.values(), timeout=min(8, settings.un_news_wait_seconds))
    for job in pending:
        job.cancel()
    articles, used = [], []
    for topic, job in jobs.items():
        if job not in done:
            continue
        try:
            rows = job.result()
        except Exception as exc:
            logger.warning("UN News topic %s unavailable (%s).", topic, type(exc).__name__)
            continue
        if rows:
            articles.extend(rows)
            used.append(topic)
    unique = dedupe_articles(articles)
    unique.sort(key=lambda a: a["published"], reverse=True)
    return unique, used


def _fetch_un_news_all() -> list[dict]:
    cached = _cache.get("un_news", settings.un_news_cache_seconds)
    if cached is not MISSING:
        return cached
    with _try_lock(_un_state.lock, settings.un_news_wait_seconds) as acquired:
        if not acquired:  # another request is already loading it and is taking long
            return _stale_or_empty("un_news")
        cached = _cache.get("un_news", settings.un_news_cache_seconds)
        if cached is not MISSING:
            return cached
        if _un_state.cooldown_remaining() > 0:
            return _stale_or_empty("un_news")

        _un_state.last_attempt = _utc_now_iso()
        _un_state.active_feeds = []
        try:
            response = requests.get(
                UN_NEWS_FEED,
                timeout=settings.un_news_timeout,
                headers={"User-Agent": settings.user_agent},
            )
            # A 404/410 on the aggregate link need not affect the topic feeds.
            # Do not issue follow-on requests after an access denial or 429.
            if response.status_code == 429:
                retry = _parse_retry_after(response.headers.get("Retry-After"))
                _record_failure(_un_state, "rate_limited", "HTTP 429 Too Many Requests",
                                retry or settings.source_error_cooldown_seconds)
                return _stale_or_empty("un_news")
            missing = response.status_code in (404, 410)
            articles = [] if missing else _read_un_response(response)
            if articles:
                _un_state.active_feeds = ["all"]
            else:
                reason = f"HTTP {response.status_code}" if missing else "no dated stories"
                logger.info("UN News main feed returned %s. Checking UN topic feeds.", reason)
                articles, feeds = _un_topic_articles()
                if not articles:
                    _record_failure(_un_state, "error", f"Main feed: {reason}. No usable topic stories.",
                                    settings.source_error_cooldown_seconds)
                    return _stale_or_empty("un_news")
                _un_state.active_feeds = feeds
                logger.info("UN News topic feeds used: %s", ", ".join(feeds))
        except Exception as error:
            _record_failure(_un_state, "error", error, settings.source_error_cooldown_seconds)
            return _stale_or_empty("un_news")

        _cache.set("un_news", articles)
        _record_success(_un_state, len(articles))
        return articles


def fetch_un_news(limit: int = 10) -> list[dict]:
    """Latest UN News articles (cached; falls back to the last good result)."""
    return _fetch_un_news_all()[:limit]


# ---------------------------------------------------------------------------
# GDELT
# ---------------------------------------------------------------------------
def _parse_retry_after(value: str | None) -> int | None:
    if value and value.strip().isdigit():
        return int(value.strip())
    return None


def gdelt_entry_to_article(entry: dict) -> dict | None:
    url = (entry.get("url") or "").strip()
    title = clean_text(entry.get("title"))
    if not title or not url:
        return None
    return {
        "title": title,
        "description": "",
        "url": url,
        "published": parse_datetime(entry.get("seendate")),
        "source": "GDELT",
        "domain": (entry.get("domain") or "").strip() or None,
        "source_country": (entry.get("sourcecountry") or "").strip() or None,
        "topics": [],
    }


def fetch_gdelt_news(limit: int = 5) -> list[dict]:
    """Latest GDELT articles.

    Rate limiting: on HTTP 429 (or any other failure) GDELT is not contacted
    again until the cooldown ends. Meanwhile the last good result is served,
    or an empty list if there never was one.
    """
    cached = _cache.get("gdelt", settings.gdelt_cache_seconds)
    if cached is not MISSING:
        return cached[:limit]
    with _try_lock(_gdelt_state.lock) as acquired:
        if not acquired:  # a slow GDELT call is already in flight: never queue behind it
            return _stale_or_empty("gdelt")[:limit]
        cached = _cache.get("gdelt", settings.gdelt_cache_seconds)
        if cached is not MISSING:
            return cached[:limit]
        if _gdelt_state.cooldown_remaining() > 0:
            return _stale_or_empty("gdelt")[:limit]

        _gdelt_state.last_attempt = _utc_now_iso()
        params = {
            "query": GDELT_QUERY,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": min(GDELT_MAX_RECORDS, max(limit, settings.gdelt_fetch_limit)),
            "sort": "DateDesc",
        }
        try:
            response = requests.get(
                GDELT_URL,
                params=params,
                timeout=settings.gdelt_timeout,
                headers={"User-Agent": settings.user_agent},
            )
            if response.status_code == 429:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                _record_failure(
                    _gdelt_state, "rate_limited", "HTTP 429 Too Many Requests",
                    retry_after or settings.gdelt_cooldown_seconds,
                )
                return _stale_or_empty("gdelt")[:limit]
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as error:
            _record_failure(_gdelt_state, "error", error, settings.source_error_cooldown_seconds)
            return _stale_or_empty("gdelt")[:limit]

        raw_articles = payload.get("articles", []) if isinstance(payload, dict) else []
        articles = [a for a in (gdelt_entry_to_article(e) for e in raw_articles) if a]
        _cache.set("gdelt", articles)
        _record_success(_gdelt_state, len(articles))
        return articles[:limit]


# ---------------------------------------------------------------------------
# Combining sources
# ---------------------------------------------------------------------------
_TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "ref"}


def normalize_url(url: str | None) -> str:
    """Canonical form of a URL for duplicate detection (not for linking)."""
    if not url:
        return ""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    query = urlencode(
        sorted(
            (k, v)
            for k, v in parse_qsl(parts.query)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        )
    )
    path = parts.path.rstrip("/")
    return f"{host}{path}" + (f"?{query}" if query else "")


def normalize_title(title: str | None) -> str:
    return _SPACE_RE.sub(" ", re.sub(r"[^a-z0-9]+", " ", (title or "").lower())).strip()


def dedupe_articles(articles: list[dict]) -> list[dict]:
    """Drop repeats by canonical URL or (long enough) identical title.

    The first occurrence wins, so list preferred sources first.
    """
    unique: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for article in articles:
        url_key = normalize_url(article.get("url"))
        title_key = normalize_title(article.get("title"))
        if not url_key:
            continue
        if url_key in seen_urls or (len(title_key) >= 25 and title_key in seen_titles):
            continue
        seen_urls.add(url_key)
        if len(title_key) >= 25:
            seen_titles.add(title_key)
        unique.append(article)
    return unique


def _safe_fetch(fetcher, limit: int) -> list[dict]:
    try:
        return fetcher(limit)
    except Exception:
        logger.exception("Unexpected failure in %s", getattr(fetcher, "__name__", fetcher))
        return []


def _within(future, seconds: float, label: str) -> list[dict]:
    try:
        return future.result(timeout=max(0.0, seconds))
    except FutureTimeout:
        logger.warning("%s did not answer within %.0fs; continuing without it (it keeps loading).", label, seconds)
        return []


def collect_articles(un_limit: int, gdelt_limit: int) -> list[dict]:
    """Fetch both sources in parallel, de-duplicate, sort newest first.

    Each source degrades independently, and a slow source never holds up the answer:
    GDELT is waited for at most `gdelt_wait_seconds`. If it is not ready, the feed is
    served without it while the call finishes in the background and fills the cache.
    Undated articles sort last.
    """
    started = _monotonic()
    un_future = _pool.submit(_safe_fetch, fetch_un_news, un_limit)
    gdelt_future = _pool.submit(_safe_fetch, fetch_gdelt_news, gdelt_limit)
    un = _within(un_future, settings.un_news_wait_seconds, "UN News")
    gdelt = _within(gdelt_future, max(0, settings.gdelt_wait_seconds - (_monotonic() - started)), "GDELT")
    articles = dedupe_articles(un + gdelt)
    articles.sort(key=lambda a: a.get("published") or "", reverse=True)
    return articles


def fetch_all_events(limit: int = 20) -> list[dict]:
    """Newest `limit` unique articles across all available sources.

    Same name and meaning as before, but it now sorts *before* slicing, so GDELT
    articles are no longer dropped just because UN News filled the list.
    """
    return collect_articles(limit, limit)[:limit]


def _press_news(limit: int) -> list[dict]:
    """Try the UN meetings and press releases feed on its own host."""
    with _try_lock(_press_state.lock) as acquired:
        cached = _cache.get("press", 300)
        if cached is not MISSING:
            return cached[:limit]
        if not acquired or _press_state.cooldown_remaining() > 0:
            return []
        _press_state.last_attempt = _utc_now_iso()
        try:
            res = requests.get(PRESS_FEED, timeout=(10, 10),
                               headers={"User-Agent":settings.user_agent})
            if res.status_code == 429:
                _record_failure(_press_state, "rate_limited", "HTTP 429 Too Many Requests",
                                _parse_retry_after(res.headers.get("Retry-After")) or 900)
                return []
            items = [dict(row, source="UN Press") for row in _read_un_response(res)
                     if row["url"].startswith("https://press.un.org/")]
            if not items:
                raise ValueError("No dated UN press releases")
            items = dedupe_articles(items)
            items.sort(key=lambda a: a["published"], reverse=True)
            _cache.set("press",items)
            _record_success(_press_state,len(items))
            return items[:limit]
        except Exception as exc:
            _record_failure(_press_state, "error", _failure_detail(exc),
                            settings.source_error_cooldown_seconds)
            return []


def _saved_news(limit: int) -> list[dict]:
    """Dated UN News index. Never mark a file read as a live feed success."""
    _saved_state.last_attempt = _utc_now_iso()
    try:
        entries = json.loads(ARCHIVE.read_text(encoding="utf-8"))
        rows = [dict(row, source="Saved UN News") for row in
                (entry_to_article(item) for item in entries)
                if row and row["published"] and row["url"].startswith("https://news.un.org/")]
        if not rows:
            raise ValueError("No saved articles")
        _saved_state.status = "saved"
        _saved_state.article_count = len(rows)
        _saved_state.last_error = None
        return sorted(rows, key=lambda a: a["published"], reverse=True)[:limit]
    except (ValueError, OSError, AttributeError, TypeError) as exc:
        _record_failure(_saved_state, "error", type(exc).__name__, 0)
        return []


def _failure_detail(exc):
    code = getattr(getattr(exc, "response", None), "status_code", None)
    return f"HTTP {code}" if code else type(exc).__name__


def _world_rss(state, url, hosts, limit):
    """Only follow dated public stories linked by the expected publisher."""
    with _try_lock(state.lock) as acquired:
        cached = _cache.get(state.label, 300)
        if cached is not MISSING:
            return cached[:limit]
        if not acquired or state.cooldown_remaining():
            return []
        state.last_attempt = _utc_now_iso()
        try:
            res = requests.get(url, timeout=(12, 12), headers={"User-Agent": settings.user_agent})
            if res.status_code == 429:
                _record_failure(state, "rate_limited", "HTTP 429 Too Many Requests",
                                _parse_retry_after(res.headers.get("Retry-After")) or 900)
                return []
            rows = [dict(r, source=state.label) for r in _read_un_response(res)
                    if r["domain"] in hosts and r["url"].startswith("https://")]
            rows = sorted(dedupe_articles(rows), key=lambda r: r["published"], reverse=True)
            if not rows:
                _record_failure(state, "error", "No dated stories from this publisher",
                                settings.source_error_cooldown_seconds)
                return []
            _cache.set(state.label, rows)
            _record_success(state, len(rows))
            return rows[:limit]
        except Exception as exc:
            _record_failure(state, "error", _failure_detail(exc), settings.source_error_cooldown_seconds)
            return []


def _remember(rows):
    # Keep just one local snapshot. A repeated cache read must not advance its timestamp.
    try:
        data = json.dumps(rows[:125], ensure_ascii=False)
        with closing(sqlite3.connect(str(HISTORY), timeout=0.4)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS news (id INTEGER PRIMARY KEY, saved TEXT, items TEXT)")
            db.execute("INSERT INTO news VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "saved=excluded.saved,items=excluded.items WHERE items!=excluded.items",
                       (_utc_now_iso(), data))
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        logger.warning("Could not save last news feed (%s)", type(exc).__name__)


def _last_good(limit):
    if not HISTORY.is_file():
        return []
    _last_state.last_attempt = _utc_now_iso()
    try:
        with closing(sqlite3.connect(str(HISTORY), timeout=0.4)) as db:
            record = db.execute("SELECT saved,items FROM news WHERE id=1").fetchone()
        if not record:
            return []
        saved, text = record
        articles = []
        for row in json.loads(text):
            if (isinstance(row, dict) and isinstance(row.get("title"), str)
                    and isinstance(row.get("url"), str) and row["url"].startswith(("https://", "http://"))
                    and parse_datetime(row.get("published"))
                    and row.get("source") in ("UN News", "GDELT", "UN Press", "BBC World", "Al Jazeera")):
                articles.append(dict(row, source="Saved · " + row["source"]))
        if not articles:
            return []
        _last_state.status = "saved"
        _last_state.last_success = saved
        _last_state.article_count = len(articles)
        _last_state.last_error = None
        return articles[:limit]
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        _record_failure(_last_state, "error", type(exc).__name__, 0)
        return []


def dashboard_articles(un_limit: int, gdelt_limit: int) -> list[dict]:
    """Give the main feeds a head start. Slow providers finish in the background."""
    primary = [
        (_pool.submit(_safe_fetch, fetch_un_news, un_limit), _un_state, "un_news", settings.un_news_cache_seconds),
        (_pool.submit(_safe_fetch, fetch_gdelt_news, gdelt_limit), _gdelt_state, "gdelt", settings.gdelt_cache_seconds),
    ]
    def current():
        # Do not relabel stale results from the per-provider fallback as live.
        return [row for job, state, key, ttl in primary if job.done() and state.status == "ok"
                and _cache.get(key, ttl) is not MISSING for row in job.result()
                if row.get("published") and row.get("title") and row["url"].startswith(("http://", "https://"))]

    wait([job for job, *_ in primary], timeout=2)
    rows = current()
    if not rows:
        press = _extra_pool.submit(_safe_fetch, _press_news, un_limit)
        bbc = _extra_pool.submit(_world_rss, _bbc_state, BBC_FEED,
                                 {"www.bbc.com", "www.bbc.co.uk", "bbc.com", "bbc.co.uk"}, un_limit)
        aj = _extra_pool.submit(_world_rss, _aj_state, AJ_FEED,
                                {"www.aljazeera.com", "aljazeera.com"}, un_limit)
        pending = {press, bbc, aj, primary[0][0], primary[1][0]}
        deadline = time.monotonic() + 14
        while pending and time.monotonic() < deadline:
            _, pending = wait(pending, timeout=max(0, deadline-time.monotonic()), return_when=FIRST_COMPLETED)
            if current() or any(j.done() and j.result() for j in (press, bbc, aj)):
                wait(pending, timeout=0.45)
                break
        rows = current() or (press.result() if press.done() else [])
        if not rows:
            rows = [r for j in (bbc, aj) if j.done() for r in j.result()][:un_limit]
    if rows:
        rows = sorted(dedupe_articles(rows), key=lambda r: r["published"], reverse=True)
        _remember(rows)
        return rows
    return _last_good(un_limit + gdelt_limit) or _saved_news(un_limit)
