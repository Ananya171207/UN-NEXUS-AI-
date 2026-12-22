from collections import OrderedDict
from dataclasses import replace
from unittest.mock import Mock
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import country_data, tracker, llm, sdg_sources, sdg_data_service, worldbank
from app.sdg_data.indicator_map import get_indicator
from app.sdg_data.types import SeriesResult
from tests.test_comparison import all_metadata, fake_fetch

BASE = '/api/countries/IND/sdg/detail/3'
NOTE = {'policy':'Examine access to local health services and track life expectancy.', 'reading':'Life expectancy rose between the recorded observations.',
        'caution':'Reporting years differ across these measures.',
        'question':'How does access vary by district?'}


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setattr(sdg_data_service, 'snapshot_dir', lambda: str(tmp_path))
    monkeypatch.setattr(country_data, 'load_metadata', all_metadata)
    monkeypatch.setattr(tracker, '_pages', OrderedDict())
    monkeypatch.setattr(tracker, '_answers', OrderedDict())
    monkeypatch.setattr(sdg_data_service, 'get_series', lambda iso,key: SeriesResult('error',iso,key))
    monkeypatch.setattr(llm,'settings',replace(llm.settings,groq_api_key='testonly'))
    send=Mock(return_value=NOTE)
    monkeypatch.setattr(llm,'dashboard_groq_json',send)
    with TestClient(app) as client:
        yield client,send


def test_all_goals_in_india_have_dated_saved_observations(local):
    c,send=local
    assert len(c.get('/api/sdg/catalogue').json()) == 17
    measures=set()
    for n in range(1,18):
        data=c.get(f'/api/countries/IND/sdg/detail/{n}').json()
        assert data['version']
        for r in data['indicators']:
            assert r['stale'] and r['year'] and r['sourceCode'] and r['value']==r['history'][-1]['value']
            assert n in r['goals']
            measures.add(r['key'])
    assert len(measures)==28
    send.assert_not_called()


def test_analysis_is_bound_to_country_goal_and_version(local):
    c,send=local
    version=c.get(BASE).json()['version']
    post=lambda base: c.post(base+'/analysis',params={'version':version}).json()
    assert post(BASE.replace('IND','USA'))['status']=='changed'
    assert post(BASE[:-1]+'4')['status']=='changed'
    send.assert_not_called()
    assert post(BASE)['analysis']==NOTE
    assert post(BASE)['status']=='cached'
    assert send.call_count==1
    body=json.loads(send.call_args.args[1])
    assert body['country']=='India' and len(body['observations'])==3
    assert all(x['stale'] for x in body['observations'])


def test_no_quota_or_credentials_does_not_remove_observations(local,monkeypatch):
    c,send=local
    page=c.get(BASE).json()
    url=BASE+'/analysis?version='+page['version']
    send.side_effect=llm.LLMHTTPError('groq',429)
    assert c.post(url).json()['status']=='limited'
    assert send.call_count==1
    monkeypatch.setattr(llm,'settings',replace(llm.settings,groq_api_key=''))
    assert c.post(url).json()['status']=='disabled'
    assert c.get(BASE).json()['version']==page['version']


def test_reject_unverified_figures_and_empty_response(local):
    c,send=local
    page=c.get(BASE).json()
    send.side_effect=[{**NOTE,'reading':'The value is 9000'},{},{}]
    assert c.post(BASE+'/analysis',params={'version':page['version']}).json()=={'status':'rejected'}


def test_country_filter_and_foreign_series(monkeypatch):
    raw=[{'geoAreaCode':'076','series':'EG_ACS_ELEC','value':'91','timePeriodStart':2024},
         {'geoAreaCode':'356','series':'WRONG','value':'50','timePeriodStart':2023}]
    monkeypatch.setattr(sdg_sources,'_http_get_json',lambda *a,**kw:{'data':raw})
    assert sdg_sources.fetch_un_series('IND',get_indicator('electricity_access')) is None
    monkeypatch.setattr(sdg_sources,'_http_get_json',lambda *a,**kw:[{},[{'countryiso3code':'BRA','date':'2023','value':3}]])
    assert sdg_sources.fetch_wb_series('IND',get_indicator('electricity_access')) is None


def test_numeric_comparisons_without_groq(local,monkeypatch):
    c,send=local
    monkeypatch.setattr(llm,'settings',replace(llm.settings,groq_api_key=''))
    monkeypatch.setattr(worldbank,'fetch_country_indicators',fake_fetch({
        'IND':{'gdp':10,'gdp_growth':-1}, 'BRA':{'gdp':8,'gdp_growth':'no_data'},
        'USA':{'gdp':12,'gdp_growth':0},'CHN':{'gdp':'no_data','gdp_growth':100}}))
    data=c.get('/api/compare/insights?countries=IND,BRA,USA,CHN&indicator=gdp&expanded=true').json()
    assert data['status']=='disabled'
    stats=data['benchmarks']
    assert stats['peerMedian']==10 and set(stats['closest'])=={'BRA','USA'}
    growth=next(x for x in stats['context'] if x['key']=='gdp_growth')
    assert growth['india']==-1 and growth['peerMedian']==0 and growth['peers']==['USA']
    send.assert_not_called()


def test_one_request_recovers_and_uses_displayed_benchmarks(local):
    c,send=local
    report=c.get(BASE).json()
    send.side_effect=[llm.LLMError("short"),{**NOTE,'reading':'Unsupported value 30'},NOTE]
    answer=c.post(BASE+'/analysis',params={'version':report['version']}).json()
    assert send.call_count==3 and answer['analysis']==NOTE
    facts=json.loads(send.call_args.args[1])['observations']
    for fact,row in zip(facts,report['indicators']):
        assert fact['benchmark']==row['benchmark']
        b=row['benchmark']
        assert b and all(p['country']!='IND' for p in b['peers'])
        assert all(p['gap']==p['value']-row['value'] for p in b['peers'])
    assert c.post(BASE+'/analysis',params={'version':report['version']}).json()['status']=='cached'
    assert send.call_count==3


def test_comparisons_exclude_self_and_nonmatching_sources(local):
    c,_=local
    for goal in range(1,18):
        rows=c.get('/api/countries/IND/sdg/detail/'+str(goal)).json()['indicators']
        assert any(r.get('benchmark') for r in rows)
        for r in rows:
            if not r['benchmark']:
                continue
            b=r['benchmark']
            assert b['aligned']==all(p['year']==r['year'] for p in b['peers'])
            assert (b['median'] is not None)==b['aligned']
            assert not tracker._benchmark('IND',get_indicator(r['key']),{**r,'sourceCode':'WRONG'})
    brazil=c.get('/api/countries/BRA/sdg/detail/7').json()
    for r in brazil['indicators']:
        assert all(p['country']!='BRA' for p in r['benchmark']['peers'])


def test_zero_median_and_ties_do_not_disappear(local,monkeypatch):
    c,_=local
    d=get_indicator('life_expectancy')
    value=tracker._saved('IND',d)
    row=c.get(BASE).json()['indicators'][-1]
    from app.sdg_data.types import Observation
    def example(iso,d,src):
        if iso in ('CHN','USA'):
            return replace(value, country_iso3=iso, observations=(Observation(row['year'],0),))
    monkeypatch.setattr(tracker,'_saved',example)
    data=tracker._benchmark('IND',d,row)
    assert data['median']==0 and data['closest']==['China','United States']
