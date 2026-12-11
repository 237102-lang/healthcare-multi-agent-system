import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.h3_api import router, scenario_input, demo
from backend.agents.h3_optimizer import optimize_groups

app=FastAPI(); app.include_router(router); client=TestClient(app)

@pytest.mark.parametrize('scenario,decision,assigned',[
    ('baseline','proposed',2),('ranking','proposed',2),('tradeoff','proposed',2),('capacity_split','hold',2),
    ('road_closed','proposed',2),('power_failure','hold',0)])
def test_demo(scenario,decision,assigned):
    response=client.post('/h3/demo/'+scenario)
    assert response.status_code==200
    d=response.json(); o=d['optimization']
    assert d['simulated'] and not d['sent_to_hub']
    assert d['recommendation']['decision_state']==decision
    assert o['optimal'] and d['patient_count']-o['unassigned_patients']==assigned
    assert sum(a['patient_count'] for a in o['assignments'])==assigned
    assert len({a['group_id'] for a in o['assignments']})==len(o['assignments'])
    if scenario=='capacity_split': assert len({a['facility_id'] for a in o['assignments']})==2
    if scenario in ('road_closed','tradeoff'): assert all(a['facility_id']=='FAC-DEMO-01' for a in o['assignments'])

def test_shared_capacity_partial():
    inp,routes,v=scenario_input('capacity_split')
    inp.snapshots=inp.snapshots[:1]
    o=optimize_groups(inp,routes,v)
    assert o['optimal'] and o['status']=='partial' and o['unassigned_patients']==1

def test_budget_not_optimal():
    inp,routes,v=scenario_input('capacity_split')
    o=optimize_groups(inp,routes,v,node_limit=1)
    assert not o['optimal'] and o['nodes']==1

def test_stale_route():
    inp,routes,v=scenario_input('baseline')
    routes.routes[0].valid_until=inp.now
    assert optimize_groups(inp,routes,v)['unassigned_patients']==2

def test_unknown_scenario():
    assert client.post('/h3/demo/not-a-scenario').status_code==422

def test_candidate_api():
    inp,_,_=scenario_input('baseline')
    assert client.post('/h3/candidates',json=inp.model_dump(mode='json')).json()['candidates'][0]['facility_id']=='FAC-DEMO-01'

def test_rank_api():
    inp,routes,v=scenario_input('baseline')
    selected=client.post('/h3/candidates',json=inp.model_dump(mode='json')).json()
    response=client.post('/h3/rank',json={'inputs':inp.model_dump(mode='json'),'candidates':selected,'routes':routes.model_dump(mode='json'),'current_road_state_version':v})
    assert response.status_code==200 and response.json()['decision_state']=='proposed'

def test_optimizer_deterministic():
    inp,routes,v=scenario_input('capacity_split')
    assert optimize_groups(inp,routes,v)==optimize_groups(inp,routes,v)


def test_search_avoids_greedy_trap():
    inp,routes,v=scenario_input('capacity_split')
    # Group 1 can use either hospital; group 2 needs ICU at the faster hospital.
    raw=inp.model_dump(mode='json')
    raw['groups'][0]['group_id']='A-flexible'
    raw['groups'][1]['group_id']='Z-constrained'
    raw['groups'][0]['resource_demand']={'general_bed':1}
    raw['groups'][0]['care_needs']=['emergency_department']
    raw['snapshots'][0]['resources'][0]['available']=1
    raw['snapshots'][1]['resources'][0]['available']=1
    raw['snapshots'][0]['resources'][1]['available']=0
    from backend.schemas.internal import CandidateInput
    out=optimize_groups(CandidateInput.model_validate(raw),routes,v)
    assert out['optimal'] and out['unassigned_patients']==0
    assert {a['group_id']:a['facility_id'] for a in out['assignments']}=={'A-flexible':'FAC-DEMO-01','Z-constrained':'HOSP-LAB-02'}
