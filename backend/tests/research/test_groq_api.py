
"""API tests for the GroqCloud provider.
GroqCloud, Tavily and web pages are mocked by tests.fakes.World.
"""
import pytest
from fastapi.testclient import TestClient

from .fakes import UNICEF_URL, World, build_app, make_settings

Q = {"question": "What is the global level of child mortality?"}


def groq_settings(**kw):
    return make_settings(
        ai_provider="groq",
        groq_api_key="test-groq-key-123",
        groq_model="groq-test",
        groq_max_retries=0,
        anthropic_api_key=None,
        **kw,
    )


def test_groq_end_to_end_with_validated_citations():
    world = World()

    with TestClient(build_app(world, groq_settings())) as client:
        response = client.post("/api/research/ask", json=Q)

    body = response.json()

    assert response.status_code == 200, response.text

    assert {
        item["id"]: item["url"]
        for item in body["citations"]
    }["S1"] == UNICEF_URL

    assert [
        item["label"]
        for item in body["statistics"]
    ] == ["Under-5 deaths"]

    assert body["research_metadata"]["model"] == "groq-test"

    call = world.groq_calls("submit_research")[0]

    assert call["tools"][0]["type"] == "function"
    assert call["tools"][0]["name"] == "submit_research"

    assert call["tool_choice"] == {
        "type": "function",
        "name": "submit_research",
    }

    assert "4.9 million children" in str(call["input"])

    requests = world.to("api.groq.com")

    assert len(requests) > 0

    request = requests[0]

    assert request.headers["authorization"] == "Bearer test-groq-key-123"
    assert "test-groq-key-123" not in str(request.url)

    assert world.to("api.anthropic.test") == []


def test_status_and_missing_groq_key():
    world = World()

    with TestClient(build_app(world, groq_settings())) as client:
        status = client.get("/api/research/status").json()

    assert status["ready"]
    assert status["ai"]["provider"] == "groq"
    assert status["ai"]["model"] == "groq-test"

    settings = make_settings(
        ai_provider="groq",
        groq_api_key=None,
        anthropic_api_key=None,
    )

    with TestClient(build_app(world, settings)) as client:
        response = client.post("/api/research/ask", json=Q)

    error = response.json()["error"]

    assert error["code"] == "not_configured"
    assert "GROQ_API_KEY" in error["message"]
    assert "ANTHROPIC" not in error["message"]


@pytest.mark.parametrize(
    "status,message,http_status,code",
    [
        (400, "Invalid API key", 502, "ai_auth_failed"),
        (403, "Permission denied", 502, "ai_auth_failed"),
        (404, "Model not found", 502, "ai_model_not_found"),
        (429, "Rate limit exceeded", 429, "ai_rate_limited"),
        (503, "Service overloaded", 503, "ai_overloaded"),
    ],
)
def test_groq_errors_are_mapped(
    status,
    message,
    http_status,
    code,
):
    world = World()

    world.groq_status = status
    world.groq_error = {
        "error": {
            "message": message,
            "type": "api_error",
            "code": "test_error",
        }
    }

    with TestClient(build_app(world, groq_settings())) as client:
        response = client.post("/api/research/ask", json=Q)

    assert response.status_code == http_status
    assert response.json()["error"]["code"] == code

    assert "test-groq-key-123" not in response.text
