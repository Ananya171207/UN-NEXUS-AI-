import pytest
from app.services import events, event_sources as es
from tests.test_event_sources import FakeResponse
from fastapi.testclient import TestClient
from app.main import app


def reset():
    events.clear_cache()
    es.reset_state()


@pytest.fixture
def api():
    reset()
    with TestClient(app) as client:
        yield client
    reset()


def rss(link, title):
    xml = f"""<rss version="2.0"><channel><item>
        <title>{title}</title><link>{link}</link>
        <pubDate>Sun, 20 Dec 2026 15:50:30 GMT</pubDate>
        </item></channel></rss>"""
    return FakeResponse(content=xml.encode())


def test_external_backups_then_persistent_recovery(api, monkeypatch):
    calls = []
    def get(url, **kw):
        calls.append(url)
        if url == es.BBC_FEED:
            return rss("https://www.bbc.co.uk/news/example", "Education in India")
        if url == es.AJ_FEED:
            return rss("https://www.aljazeera.com/news/example", "Health in Kenya")
        if url == es.GDELT_URL:
            return FakeResponse(429, headers={"Retry-After": "802"})
        return FakeResponse(404)
    monkeypatch.setattr(es.requests, "get", get)
    rows = api.get("/api/events").json()
    assert {r['source'] for r in rows} == {"BBC World", "Al Jazeera"}
    assert es.HISTORY.is_file()
    events.clear_cache()
    assert api.get("/api/events").json() == rows
    assert calls.count(es.GDELT_URL) == calls.count(es.BBC_FEED) == 1
    reset()
    monkeypatch.setattr(es.requests, "get", lambda *a, **kw: FakeResponse(404))
    saved = api.get("/api/events").json()
    assert {r['source'] for r in saved} == {"Saved · BBC World", "Saved · Al Jazeera"}
    assert {r['url'] for r in rows} == {r['url'] for r in saved}
    assert {r['occurredAt'] for r in rows} == {r['occurredAt'] for r in saved}
    assert any(s['source'] == 'Saved feed' and s['status'] == 'saved'
               for s in api.get("/api/events/status").json())
    reset()
    monkeypatch.setattr(es.requests, "get", lambda url, **kw:
                        rss("https://news.un.org/en/test", "Floods in Brazil")
                        if url == es.UN_NEWS_FEED else FakeResponse(404))
    assert api.get("/api/events").json()[0]['source'] == "UN News"


def test_bad_snapshot_or_links_never_replace_archive(api, monkeypatch):
    es.HISTORY.write_bytes(b"not a sqlite cache")
    monkeypatch.setattr(es.requests, "get", lambda url, **kw:
                        rss("https://spoof.example/test", "Bad link")
                        if url in (es.BBC_FEED, es.AJ_FEED) else FakeResponse(404))
    rows = api.get("/api/events").json()
    assert len(rows) == 30 and all(r["source"] == "Saved UN News" for r in rows)


def test_unavailable_disk_does_not_break_live_fetch(api, monkeypatch):
    monkeypatch.setattr(es,"HISTORY", es.HISTORY.parent / "gone" / "news.sqlite3")
    monkeypatch.setattr(es.requests, "get", lambda url, **kw:
        rss("https://www.bbc.com/news/test", "Schools in Chile") if url == es.BBC_FEED else FakeResponse(404))
    assert api.get("/api/events").json()[0]["source"] == "BBC World"
