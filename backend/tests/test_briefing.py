import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import ai_common, briefing, llm

URL = "/api/overview/briefing"


def article(i=1, title="India reports floods and school closures", **extra):
    return dict(title=title, url=f"https://news.un.org/en/story/{i}",
                source="Saved UN News", occurredAt="2026-12-20T10:00:00Z",
                severity="high", **extra)


def reply(text="Floods disrupted schools in India."):
    return {k: {"text": text, "refs": [1]} for k in briefing.SECTIONS}


@pytest.fixture()
def provider(monkeypatch):
    llm.reset_state()
    cfg = replace(briefing.settings, groq_api_key="private-test-only")
    monkeypatch.setattr(briefing, "settings", cfg)
    monkeypatch.setattr(llm, "settings", cfg)
    monkeypatch.setattr(briefing.events, "get_events", lambda: [article()])
    response = Mock(status_code=200)
    response.json.return_value = {"choices": [{"message": {"content": json.dumps(reply())}}]}
    send = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", send)
    yield send
    llm.reset_state()


def test_dashboard_groq_endpoint_with_sources(provider):
    with TestClient(app) as client:
        response = client.get(URL)
        assert response.status_code == 200
        assert "private-test-only" not in response.text
        data = response.json()
        assert data["saved"] and data["status"] == "generated"
        assert data["asOf"] == "2026-12-20"
        assert set(data["sections"]) == set(briefing.SECTIONS)
        for section in data["sections"].values():
            assert section["sources"][0]["url"] == article()["url"]
            assert section["text"]
    args = provider.call_args
    assert args.args[0] == llm.GROQ_URL
    assert args.kwargs["headers"]["Authorization"] == "Bearer private-test-only"
    assert args.kwargs["json"]["model"] == "openai/gpt-oss-20b"
    assert "private-test-only" not in str(args.kwargs["json"])


def test_two_tabs_one_request_and_expiry(provider, monkeypatch):
    now = [100000.]
    monkeypatch.setattr(briefing, "time", Mock(time=lambda: now[0]))
    with ThreadPoolExecutor(max_workers=4) as pool:
        out = list(pool.map(lambda _: briefing.get_briefing(), range(4)))
    assert sum(r["cached"] for r in out) == 3
    now[0] += 1799
    assert briefing.get_briefing()["refreshSeconds"] == 1
    assert provider.call_count == 1
    now[0] += 1
    assert not briefing.get_briefing()["cached"]
    assert provider.call_count == 2


def test_persistent_cache(provider, monkeypatch, tmp_path):
    path = str(tmp_path / "cache.db")
    for i in range(2):
        ai_common.set_cache(ai_common.AICache(path))
        assert briefing.get_briefing()["cached"] == bool(i)
    assert provider.call_count == 1


@pytest.mark.parametrize("code,status", [(401, "credentials"), (429, "limited"), (503, "unavailable")])
def test_errors_keep_links(provider, code, status):
    provider.return_value.status_code = code
    provider.return_value.headers = {"Retry-After": "60"}
    data = briefing.get_briefing()
    assert data["status"] == status and data["sections"]["global"]["sources"]
    assert not data["sections"]["global"]["text"]
    if code == 429:
        assert briefing.get_briefing()["status"] == "limited"
    assert provider.call_count == 1


def test_disabled(provider, monkeypatch):
    monkeypatch.setattr(briefing, "settings", replace(briefing.settings, groq_api_key=""))
    assert briefing.get_briefing()["status"] == "disabled"
    provider.assert_not_called()


def test_missing_india_and_dangerous_urls(provider, monkeypatch):
    monkeypatch.setattr(briefing.events, "get_events", lambda: [
        article(title="Indian Ocean partnership"), {**article(), "url": "javascript:alert(1)"}])
    data = briefing.get_briefing()
    assert data["count"] == 1
    assert data["sections"]["india"] == {"text": None, "sources": []}


@pytest.mark.parametrize("bad", [
    {"refs": [99], "text": "Invalid"}, {"refs": [True], "text": "Invalid"},
    {"refs": [1], "text": "Loss of 920 million"}, {"refs": [1], "text": "See https://bad.test"}])
def test_bad_sources_are_dropped(provider, bad, monkeypatch):
    monkeypatch.setattr(llm, "dashboard_groq_json", lambda *_: {"global": bad})
    data = briefing.get_briefing()
    assert data["status"] == "rejected"
    assert data["sections"]["global"]["text"] is None
    assert data["sections"]["global"]["sources"][0]["url"] == article()["url"]


def test_no_sources_skip_ai(provider, monkeypatch):
    monkeypatch.setattr(briefing.events, "get_events", lambda: [])
    assert briefing.get_briefing()["status"] == "empty"
    provider.assert_not_called()


def test_india_in_large_feed(provider, monkeypatch):
    monkeypatch.setattr(briefing.events, "get_events", lambda: [
        article(i, "Other news") for i in range(2, 100)] + [article()])
    data = briefing.get_briefing()
    assert data["count"] == 14
    assert data["sections"]["india"]["sources"][0]["url"] == article()["url"]
