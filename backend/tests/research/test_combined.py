"""End-to-end regressions for the combined app. Providers use local transports only."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from .fakes import World, build_app, make_settings
from .test_groq_api import groq_settings, Q


@pytest.mark.parametrize("question,part", [
    ("hi", "Hi!"), ("HELLO!", "Hi!"), ("Hey bro", "Hi!"), ("What is AI?", "Artificial intelligence"),
    ("What are the SDGs?", "17 Sustainable"), ("Capital of France?", "Paris"),
])
def test_local_answers_without_keys_or_external_calls(question, part):
    world = World()
    with TestClient(build_app(world, make_settings(anthropic_api_key=None, search_api_key=None))) as c:
        body = c.post("/api/research/ask", json={"question":question}).json()
        assert body["mode"] == "local" and part in body["answer"]
        assert not body["sources"] and not body["citations"]
        second = c.post("/api/research/ask", json={"question":"Thank you", "conversation_id":body["conversation_id"]})
        assert second.json()["conversation_id"] == body["conversation_id"]
        assert not world.requests


def test_text_answer_without_search_key():
    world = World()
    calls = []
    def text(request):
        assert request.url.host == "api.groq.com"
        calls.append(json.loads(request.content))
        assert "tools" not in calls[-1]
        return httpx.Response(200,json={"output":[{"type":"message","content":[
            {"type":"output_text","text":"Plants convert light energy into chemical energy."}]}]})
    world.handler = text
    with TestClient(build_app(world, groq_settings(search_api_key=None))) as c:
        assert c.get("/api/research/status").json()["mode"] == "quick"
        body = c.post("/api/research/ask",json={"question":"Explain photosynthesis."}).json()
        assert body["mode"] == "quick" and "Plants" in body["summary"]
        assert body["research_metadata"]["sources_used"] == 0
        res = c.post("/api/research/ask",json={"question":"Explain photosynthesis.", "mode":"research"})
        assert res.status_code == 503
    assert len(calls) == 1


def test_forced_research_and_null_sections_with_tool_retry():
    world = World()
    seen = []
    original = world.handler
    def handler(request):
        if request.url.host == "api.groq.com" and json.loads(request.content)["tools"][0]["name"]=="submit_research":
            seen.append(json.loads(request.content))
            if len(seen)==1:
                return httpx.Response(400,json={"error":{"code":"tool_use_failed","message":"Tool call validation failed"}})
        return original(request)
    world.handler = handler
    world.synthesis = {**world.synthesis, "sections":None, "recommendations":None, "related_questions":None}
    with TestClient(build_app(world, groq_settings())) as c:
        response = c.post("/api/research/ask",json={**Q,"mode":"research"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "research" and body["sections"] == [] and body["recommendations"] == []
        assert body["citations"] and len(seen) == 2
        assert len(world.groq_calls("plan_research")) == 1
        assert "null" in seen[0]["tools"][0]["parameters"]["properties"]["sections"]["type"]


def test_one_origin_preserves_both_apis_and_serves_only_built_files():
    world = World()
    with TestClient(build_app(world, groq_settings())) as c:
        paths = c.get("/openapi.json").json()["paths"]
        assert all(p in paths for p in ("/api/events","/api/compare","/api/research/ask",
                                       "/api/countries/{country_code}/sdg-signals","/api/research/status"))
        assert c.get("/api/health").json()["status"] == "ok"
        assert c.get("/health").json()["status"] == "healthy"
        for name in ("/.env", "/backend/.env", "/assets/.env", "/research/config.py"):
            assert c.get(name).status_code == 404
        assert c.post("/api/research/ask", json={"question":"Hello", "mode":"unknown"}).status_code == 422
        assert not world.requests
