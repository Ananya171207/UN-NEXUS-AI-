"""Regression tests for two simultaneous feed failures and Groq throttling."""
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
import pytest

from app.services import event_sources as feeds
from research.config import Settings
from tests.research.fakes import World, build_app
from tests.research.test_groq_api import groq_settings, Q
from tests.test_event_sources import FakeResponse


def _rss(title, ident):
    return FakeResponse(content=(
        '<rss version="2.0"><channel><item>'
        f'<title>{title}</title><link>https://news.un.org/en/story/2026/12/{ident}</link>'
        '<pubDate>Thu, 17 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>'
    ).encode())


@pytest.fixture
def fresh():
    feeds.reset_state()
    yield
    feeds.reset_state()


def test_un_404_and_gdelt_429_with_one_topic_down(fresh):
    def get(url, **kwargs):
        if url == feeds.UN_NEWS_FEED:
            return FakeResponse(404)
        if url == feeds.GDELT_URL:
            return FakeResponse(429, headers={"Retry-After":"325"})
        if "/health/" in url:
            return FakeResponse(503)
        return _rss("Humanitarian work in Sudan", "1")

    with patch.object(feeds.requests, "get", side_effect=get) as http:
        events = feeds.collect_articles(50, 75)
        assert len(events) == 1 and events[0]["source"] == "UN News"
        assert events[0]["published"] == "2026-12-17T12:00:00Z"
        news, gdelt = feeds.get_source_status()
        assert news["status"] == "ok" and len(news["activeFeeds"]) == 2
        assert gdelt["status"] == "rate_limited" and gdelt["cooldownRemainingSeconds"] > 300
        count = http.call_count
        assert feeds.collect_articles(50, 75) == events and http.call_count == count


@pytest.mark.parametrize("status", [403, 429])
def test_no_topic_calls_if_blocked(fresh, status):
    with patch.object(feeds.requests, "get", return_value=FakeResponse(status)) as http:
        assert feeds.fetch_un_news() == []
        assert feeds.fetch_un_news() == []
        assert http.call_count == 1


def test_groq_planner_throttling_never_retries_or_searches():
    w = World()
    calls = []
    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(429, headers={"retry-after":"29.1"}, json={
            "error":{"message":"Too many tokens per minute for org_private"}})
    w.handler = handler
    config = groq_settings()
    config.groq_max_retries = 3
    with TestClient(build_app(w, config)) as c:
        r = c.post("/api/research/ask", json=Q)
    assert r.status_code == 429 and r.headers["Retry-After"] == "30"
    assert "tokens per minute" in r.text and "30 seconds" in r.text and "org_private" not in r.text
    assert calls == ["api.groq.com"]


def test_groq_defaults_and_env_override(monkeypatch):
    names = ("MAX_SOURCES_TO_FETCH", "MAX_EVIDENCE_CHARS", "GROQ_MAX_TOKENS",
             "GROQ_MAX_RETRIES", "MAX_SEARCH_QUERIES")
    for key in names:
        monkeypatch.delenv(key, raising=False)
    w = World()
    with TestClient(build_app(w, groq_settings())) as c:
        limits = c.get("/api/research/status").json()["limits"]
        assert limits["max_sources_per_answer"] == 4
        assert limits["max_evidence_chars"] == 5000 and limits["max_output_tokens"] == 1600
        assert limits["max_search_queries"] == 2 and limits["provider_retries"] == 0
        r = c.post("/api/research/ask", json=Q)
        assert r.status_code == 200 and r.json()["citations"]
        assert w.groq_calls("submit_research")[0]["max_output_tokens"] == 1600
    assert Settings(ai_provider="anthropic", _env_file=None).max_sources_to_fetch == 8
    monkeypatch.setenv("MAX_SOURCES_TO_FETCH", "3")
    assert Settings(_env_file=None).max_sources_to_fetch == 3
