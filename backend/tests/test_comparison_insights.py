"""Offline checks for the optional India vs World feature."""
import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient
from app.main import app
from app.services import comparison_insights as ci, country_data, llm, worldbank
from tests.test_comparison import all_metadata, fake_fetch

ENDPOINT = "/api/compare/insights"
QUERY = {"countries": "IND,USA", "indicator": "gdp"}
OUTPUT = {"interpretation": "India has a smaller economy than the United States in this selection.",
          "caution": "Total GDP does not measure income distribution.",
          "policy": "India could examine which regions benefit from investment.", "peers": ["USA"]}


@pytest.fixture
def setup(monkeypatch):
    llm.reset_state()
    monkeypatch.setattr(llm, "settings", replace(llm.settings, groq_api_key="local-dashboard-placeholder"))
    monkeypatch.setattr(ci, "_cache", {})
    monkeypatch.setattr(country_data, "load_metadata", all_metadata)
    monkeypatch.setattr(worldbank, "fetch_country_indicators", fake_fetch(
        {"IND": {"gdp": (100, "2023")}, "USA": {"gdp": (200, "2024")}, "BRA": {"gdp": "no_data"}}))
    response = Mock(status_code=200)
    response.json.return_value = {"choices": [{"message": {"content": json.dumps(OUTPUT)}}]}
    send = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", send)
    with TestClient(app) as client:
        yield client, send
    llm.reset_state()


def test_active_chart_only_and_original_api_unchanged(setup):
    client, send = setup
    plain = client.get("/api/compare", params={"countries": "IND,USA"}).json()
    assert "analysis" not in plain
    send.assert_not_called()
    data = client.get(ENDPOINT, params=QUERY).json()
    assert data["analysis"] == OUTPUT and data["status"] == "generated"
    assert data["yearsDiffer"] and data["observations"][1]["year"] == "2024"
    assert "local-dashboard-placeholder" not in str(data)
    assert send.call_args.args[0] == llm.GROQ_URL
    args = send.call_args.kwargs
    assert args["headers"]["Authorization"] == "Bearer local-dashboard-placeholder"
    body = json.loads(args["json"]["messages"][1]["content"])
    assert body["direction"] == "contextual" and body["indicator"] == "gdp"
    assert body["observations"][1]["comparedWithIndia"] == "higher"
    assert "life_expectancy" not in str(body)
    assert client.get("/api/compare", params={"countries": "IND,USA"}).json()["analytics"] == plain["analytics"]


def test_cache_sensitive_to_selection_data_and_time(setup, monkeypatch):
    client, send = setup
    clock = Mock()
    monkeypatch.setattr(ci, "time", clock)
    clock.monotonic.return_value = 0
    def get(**args):
        return client.get(ENDPOINT, params={**QUERY, **args}).json()
    assert get()["status"] == "generated"
    clock.monotonic.return_value = 1799
    assert get()["status"] == "cached"
    assert send.call_count == 1
    clock.monotonic.return_value = 1800
    assert get()["status"] == "generated"
    assert get(countries="IND,USA,CHN")["status"] == "generated"
    assert get(indicator="life_expectancy")["status"] == "generated"
    monkeypatch.setattr(worldbank, "fetch_country_indicators", fake_fetch({"USA": {"gdp": 350}}))
    assert get()["status"] == "generated"
    assert send.call_count == 5


@pytest.mark.parametrize("changes", [{"countries": "USA,CHN"}, {"countries": "IND"},
                                    {"indicator": "bad"}, {"countries": "IND,ZZZ"}])
def test_bad_requests_do_not_call_ai(setup, changes):
    client, send = setup
    assert client.get(ENDPOINT, params={**QUERY, **changes}).status_code in (400, 404)
    send.assert_not_called()


def test_insufficient_values_and_missing_dashboard_key(setup, monkeypatch):
    client, send = setup
    data = client.get(ENDPOINT, params={**QUERY, "countries": "IN,BR"}).json()
    assert data["status"] == "insufficient"
    monkeypatch.setattr(llm, "settings", replace(llm.settings, groq_api_key=""))
    assert client.get(ENDPOINT, params=QUERY).json()["status"] == "disabled"
    send.assert_not_called()


@pytest.mark.parametrize("status,expected", [(401, "credentials"), (429, "limited"), (503, "unavailable")])
def test_provider_failure_preserves_figures(setup, status, expected):
    client, send = setup
    send.return_value.status_code = status
    send.return_value.headers = {}
    data = client.get(ENDPOINT, params=QUERY).json()
    assert data["status"] == expected and data["observations"][0]["value"] == 100
    assert "analysis" not in data and send.call_count == (2 if status == 503 else 1)


@pytest.mark.parametrize("bad", [{"peers": ["CHN"]}, {"interpretation": "India is superior."},
                                 {"policy": "https://bad.test"}, {"caution": "GDP increased by 67%."}])
def test_bad_results_rejected(setup, bad):
    client, send = setup
    send.return_value.json.return_value = {"choices": [{"message": {"content": json.dumps({**OUTPUT, **bad})}}]}
    assert client.get(ENDPOINT, params=QUERY).json()["status"] == "rejected"


def test_timeout_no_raw_error(setup):
    client, send = setup
    send.side_effect = requests.Timeout("private detail")
    res = client.get(ENDPOINT, params=QUERY)
    assert res.json()["status"] == "unavailable" and "private detail" not in res.text


def test_one_click_recovers_twice_with_selected_peers(setup):
    client, send = setup
    good = {**OUTPUT, "peers": ["CHN"], "interpretation": "India and China report different GDP levels."}
    def attempt(value):
        result = Mock(status_code=200)
        result.json.return_value = {"choices": [{"message": {"content": value}}]}
        return result
    send.side_effect = [attempt("not valid json"), attempt(json.dumps(OUTPUT)), attempt(json.dumps(good))]
    params = {**QUERY, "countries": "IND,CHN"}
    data = client.get(ENDPOINT, params=params).json()
    assert data["status"] == "generated" and data["analysis"] == good
    assert send.call_count == 3
    for call in send.call_args_list:
        schema = call.kwargs["json"]["response_format"]["json_schema"]
        assert schema["strict"] and schema["schema"]["properties"]["peers"]["items"]["enum"] == ["CHN"]
    assert client.get(ENDPOINT, params=params).json()["status"] == "cached"
    assert send.call_count == 3


def test_model_schema_downgrade_keeps_validation(setup):
    client, send = setup
    send.side_effect = [Mock(status_code=400, headers={}), send.return_value]
    assert client.get(ENDPOINT, params=QUERY).json()["analysis"] == OUTPUT
    assert send.call_args.kwargs["json"]["response_format"]["type"] == "json_object"


def test_timeout_then_success_with_one_click(setup):
    client, send = setup
    send.side_effect = [requests.Timeout("test"), send.return_value]
    data = client.get(ENDPOINT, params=QUERY).json()
    assert data["status"] == "generated" and send.call_count == 2


def test_rate_limit_stops_immediately_and_respects_cooldown(setup):
    client, send = setup
    send.return_value.status_code = 429
    send.return_value.headers = {"Retry-After": "802"}
    for _ in range(2):
        assert client.get(ENDPOINT, params=QUERY).json()["status"] == "limited"
    assert send.call_count == 1
