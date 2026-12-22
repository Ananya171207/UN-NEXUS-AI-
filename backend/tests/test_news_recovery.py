from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services import event_sources as feeds, events
from tests.test_event_sources import FakeResponse

@pytest.mark.parametrize("press_ok", [True, False])
def test_un_missing_and_gdelt_limited(press_ok):
    calls=[]
    def get(url, **kwargs):
        calls.append(url)
        if url == feeds.GDELT_URL:
            return FakeResponse(429, headers={"Retry-After":"855"})
        if url == feeds.PRESS_FEED and press_ok:
            return FakeResponse(content=b'<rss version="2.0"><channel><item><title>Assistance in Sudan</title><link>https://press.un.org/en/story</link><pubDate>Fri, 18 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>')
        return FakeResponse(404)
    feeds.reset_state()
    events.clear_cache()
    try:
        with patch.object(feeds.requests, "get", side_effect=get), TestClient(app) as client:
            r=client.get('/api/events')
            assert r.status_code == 200
            data=r.json()
            assert len(data) == (1 if press_ok else 30)
            assert all(x['source']==('UN Press' if press_ok else 'Saved UN News') for x in data)
            assert all(x['occurredAt'] and x['url'].startswith('https://') for x in data)
            rows=client.get('/api/events/status').json()
            assert rows[1]['status']=='rate_limited'
            assert rows[-1]['status']==('ok' if press_ok else 'saved')
            assert client.get('/api/events').json()==data
            assert calls.count(feeds.GDELT_URL)==1
            assert calls.count(feeds.PRESS_FEED)==1
    finally:
        feeds.reset_state()
        events.clear_cache()
