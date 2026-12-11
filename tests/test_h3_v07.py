from uuid import uuid4
from copy import deepcopy
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.h3_api import scenario_input
from backend.h3_research_api import stress_input, challenge_input
from backend.agents.h3_intelligence import compare
from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.schemas.internal import CandidateInput, RankingInput
from backend import h3_events


def test_fixed_reference_can_prefer_spare_capacity():
    data,routes,v=scenario_input('ranking'); raw=data.model_dump(mode='json')
    for s in raw['snapshots']:
        for r in s['resources']:
            if r['resource_type'] in ('general_bed','icu_bed','operating_room'):
                r.update(total=20,available=18 if s['facility_id']=='FAC-DEMO-01' else 3)
    data=CandidateInput.model_validate(raw)
    out=rank_hospitals(RankingInput(inputs=data,candidates=select_candidates(data),routes=routes,current_road_state_version=v))
    assert out.ranked_hospitals[0].facility_id=='FAC-DEMO-01'
    assert out.ranked_hospitals[0].score==pytest.approx(.7/(1+300/600)+.3*.8)


def test_auto_small_does_not_run_all_solvers():
    result=compare(*challenge_input(),mode='auto')
    assert [r['engine'] for r in result['rows']]==['greedy','branch_and_bound']
    assert result['selected_engine']=='branch_and_bound' and result['selected_optimal']


def test_auto_large_has_feasible_fallback():
    result=compare(*stress_input(500),mode='auto',node_limit=10)
    assert result['rows'][1]['engine']=='cp_sat'
    chosen=next(r for r in result['rows'] if r['engine']==result['selected_engine'])
    assert chosen['assigned']>=result['rows'][0]['assigned']


def test_priority_eta_optimized_when_allocation_ties():
    data,routes,v,priorities=stress_input(10)
    result=compare(data,routes,v,priorities)
    bb=result['rows'][1]
    assert bb['optimal']
    for row in result['rows']:
        if row['optimal']:
            assert row['priority_eta_seconds']==bb['priority_eta_seconds']


def event(sequence=1):
    data,routes,v=scenario_input('ranking')
    return h3_events.EvidenceEvent(event_id=uuid4(),sequence=sequence,source='coordinator',inputs=data,routes=routes,road_version=v)


def update(old,seq=2):
    raw=old.model_dump(mode='json'); raw.update(sequence=seq,event_id=str(uuid4()),source='H4',road_version=old.road_version+1)
    for r in raw['routes']['routes']: r['road_state_version']=raw['road_version']
    raw['routes']['failures']=[{'facility_id':'HOSP-LAB-02','reason_code':'NO_ROUTE'}]
    return h3_events.EvidenceEvent.model_validate(raw)


def test_event_recomputes_and_keeps_audit():
    e=event(); first=h3_events.transition(e)
    assert first['selected']=='HOSP-LAB-02'
    second=h3_events.transition(update(e),first)
    assert second['previous']=='HOSP-LAB-02' and second['selected']=='FAC-DEMO-01'
    assert second['simulated'] and not second['sent_to_hub']


def test_event_order_and_stale_versions():
    e=event(); previous=h3_events.transition(e)
    with pytest.raises(ValueError): h3_events.transition(update(e,3),previous)
    with pytest.raises(ValueError): h3_events.transition(event(2))
    second=update(e); raw=second.model_dump(mode='json'); raw['road_version']=0
    with pytest.raises(ValueError): h3_events.transition(h3_events.EvidenceEvent.model_validate(raw),previous)
    raw=second.model_dump(mode='json'); raw['inputs']['snapshots'][0]['resources'][0]['available']=0
    with pytest.raises(ValueError): h3_events.transition(h3_events.EvidenceEvent.model_validate(raw),previous)


def test_ingress_disabled_and_auth(monkeypatch):
    app=FastAPI(); app.include_router(h3_events.router); client=TestClient(app)
    raw=event().model_dump(mode='json'); monkeypatch.delenv('H3_EVENT_TOKEN',raising=False)
    assert client.post('/h3/events',json=raw).status_code==503
    monkeypatch.setenv('H3_EVENT_TOKEN','a'*40)
    assert client.post('/h3/events',json=raw).status_code==401
    # This tests HTTP routing and transition, not actual PostgreSQL writes.
    monkeypatch.setattr(h3_events,'persist',lambda e: {**h3_events.transition(e),'persisted':False})
    res=client.post('/h3/events',json=raw,headers={'X-H3-Event-Token':'a'*40})
    assert res.status_code==200 and res.json()['selected']=='HOSP-LAB-02'
