import json
import httpx
import pytest
from fastapi.testclient import TestClient
from .fakes import World,build_app,make_settings,UNICEF_URL
from .test_groq_api import Q


def valid():
    return {"title":"Child health","summary":"Under-five deaths have fallen [S1].",
            "findings":[{"claim_type":"estimate","citations":["S1"],"text":"The estimate is 4.9 million [S1].",
                         "evidence_quote":"an estimated 4.9 million children under age 5 died"}],
            "limitations":[], "evidence_status":"limited"}


def chat(value, finish="stop"):
    return httpx.Response(200,json={"choices":[{"finish_reason":finish,"message":{
        "content":json.dumps(value) if isinstance(value,dict) else value}}]})


def simulate(replies,model="openai/gpt-oss-120b",bad_plan=False):
    w=World()
    default=w.handler
    calls=[]
    def handler(req):
        if req.url.path.endswith('/chat/completions'):
            data = json.loads(req.content)
            calls.append(data)
            return replies[len(calls)-1]
        if req.url.host=='api.groq.com' and bad_plan:
            return httpx.Response(200,json={"output":[]})
        return default(req)
    w.handler=handler
    cfg=make_settings(ai_provider='groq',groq_model=model)
    with TestClient(build_app(w,cfg)) as client:
        response=client.post('/api/research/ask',json=Q)
    return response,calls


@pytest.mark.parametrize("model",["openai/gpt-oss-120b","openai/gpt-oss-20b"])
def test_constrained_report_and_smaller_retry(model):
    res,calls=simulate([chat("truncated", "length"),chat(valid())],model,True)
    assert res.status_code==200 and res.json()["summary"]==valid()["summary"]
    assert res.json()['research_metadata']['planned_by']=='heuristic_fallback'
    assert not res.json()['research_metadata']['source_only']
    assert res.json()['citations'][0]['url']==UNICEF_URL
    assert len(calls)==2
    for payload in calls:
        schema=payload['response_format']['json_schema']
        assert schema['strict'] and 'tools' not in payload and payload['reasoning_effort']=='low'
        fields=schema['schema']['properties']
        assert set(fields)==set(schema['schema']['required'])
        assert 'S1' in fields['findings']['items']['properties']['citations']['items']['enum']
    assert 'statistics' not in fields


@pytest.mark.parametrize('bad',[chat('bad'),chat({**valid(),'summary':''}),
    chat('invalid partial text','length'),httpx.Response(400,json={'error':{'code':'json_validate_failed'}}),
    chat({'summary':'Fake [S99]', 'findings':[]})])
def test_invalid_output_returns_only_evidence(bad):
    r,calls=simulate([bad,bad])
    body=r.json()
    assert r.status_code==200 and len(calls)==2
    assert body['research_metadata']['source_only'] and body['findings']
    assert body['citations'] and body['citations'][0]['url']==UNICEF_URL
    assert all(f['quote_verified'] for f in body['findings'])
    assert "S99" not in r.text and "invalid partial" not in r.text and 'evil.example' not in r.text


def test_throttled_after_search_uses_retrieval():
    r,calls=simulate([httpx.Response(429,json={},headers={'Retry-After':'85'})])
    assert len(calls)==1 and r.json()['research_metadata']['source_only']
    assert '85 seconds' in r.json()['answer']
