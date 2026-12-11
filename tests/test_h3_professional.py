"""Independent synthetic tests for the professional laboratory and bounded search."""
from copy import deepcopy
from itertools import product
from random import Random
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.h3_api import router, custom_input, LabConfig
from backend.agents.h3_optimizer import optimize_groups

app=FastAPI(); app.include_router(router); client=TestClient(app)


def config():
    return {'groups':[{'patients':1,'beds':1,'icu':1,'surgery':1} for _ in range(2)],
            'hospitals':[{'beds':23,'icu':1,'surgery':2,'eta_minutes':eta,'power_confirmed':True,'route_open':True} for eta in (5,3)]}


def run(c):
    res=client.post('/h3/custom',json=c)
    assert res.status_code==200, res.text
    return res.json()


def test_final_eligibility_after_route_check():
    d=client.post('/h3/demo/road_closed').json()
    assert d['eligibility']=={'initial':2,'final':1,'evaluated':2}
    assert d['recommendation']['exclusions'][0]['facility_id']=='HOSP-LAB-02'


def test_status_is_not_workflow_connection():
    d=client.get('/h3/status').json()
    assert d['implementation']=='available' and not d['workflow_connected'] and d['simulated'] and not d['sent_to_hub']


def test_custom_split():
    d=run(config())
    assert d['scenario']=='custom' and d['simulated'] and not d['sent_to_hub']
    assert d['recommendation']['decision_state']=='hold'
    assert d['optimization']['unassigned_patients']==0
    assert {a['facility_id'] for a in d['optimization']['assignments']}=={'FAC-DEMO-01','HOSP-LAB-02'}
    assert d['optimization']['patient_eta_seconds']==480


def test_custom_group_demands():
    c=config(); c['groups']=[{'patients':4,'beds':4,'icu':0,'surgery':0}]
    d=run(c)
    assert d['patient_count']==4 and d['recommendation']['decision_state']=='proposed'
    assert d['optimization']['assignments'][0]['resource_demand']=={'general_bed':4}
    assert d['optimization']['patient_eta_seconds']==4*180


def test_custom_partial():
    c=config(); c['hospitals'][1]['route_open']=False
    d=run(c)
    assert d['optimization']['status']=='partial' and d['optimization']['unassigned_patients']==1


def test_custom_hold():
    c=config(); c['hospitals'][0]['route_open']=False; c['hospitals'][1]['power_confirmed']=False
    d=run(c)
    assert d['optimization']['status']=='hold' and d['optimization']['unassigned_patients']==2


def test_actual_timing_fields():
    t=run(config())['timing_ms']
    assert all(t[k]>=0 for k in ('filter','rank','optimize')) and t['total']>0
    assert t['total']==pytest.approx(t['filter']+t['rank']+t['optimize'])


@pytest.mark.parametrize('field,value', [('patients',0),('patients',13),('patients',1.5),('patients','1'),('beds',0),('icu',7),('surgery',-1)])
def test_invalid_group_input(field,value):
    c=config(); c['groups'][0][field]=value
    assert client.post('/h3/custom',json=c).status_code==422


@pytest.mark.parametrize('field,value',[('beds',61),('icu',-1),('surgery',4),('eta_minutes',0),('eta_minutes',121),('power_confirmed','true')])
def test_invalid_facility_input(field,value):
    c=config(); c['hospitals'][0][field]=value
    assert client.post('/h3/custom',json=c).status_code==422


def test_invalid_group_limit():
    c=config(); c['groups']*=7
    assert client.post('/h3/custom',json=c).status_code==422


def test_invalid_facility_count():
    c=config(); c['hospitals'].pop()
    assert client.post('/h3/custom',json=c).status_code==422


def test_benchmark_runs():
    d=client.post('/h3/benchmark').json()
    assert d['simulated'] and not d['sent_to_hub'] and len(d['rows'])==6
    assert all(r['runs']==5 and 0<=r['min_ms']<=r['median_ms']<=r['max_ms'] for r in d['rows'])
    assert {r['scenario']:r['assigned'] for r in d['rows']}=={'baseline':2,'ranking':2,'tradeoff':2,'capacity_split':2,'road_closed':2,'power_failure':0}


@pytest.mark.parametrize('seed',range(12))
def test_optimizer_matches_independent_exhaustive_oracle(seed):
    rng=Random(seed); c=config()
    c['groups']=[{'patients':rng.randint(1,3),'beds':rng.randint(1,4),'icu':rng.randint(0,2),'surgery':rng.randint(0,1)} for _ in range(4)]
    for h in c['hospitals']:
        h.update(beds=rng.randint(1,7),icu=rng.randint(0,4),surgery=rng.randint(0,3),eta_minutes=rng.randint(1,12),route_open=rng.choice([True,True,False]),power_confirmed=rng.choice([True,True,False]))
    inp,routes,v=custom_input(LabConfig.model_validate(c)); opt=optimize_groups(inp,routes,v)
    best=(0,0)
    for assignment in product((-1,0,1),repeat=len(c['groups'])):
        cap=deepcopy(c['hospitals']); count=cost=0; feasible=True
        for g,i in zip(c['groups'],assignment):
            if i<0: continue
            h=cap[i]
            if not h['route_open'] or not h['power_confirmed'] or any(h[k]<g[k] for k in ('beds','icu','surgery')):
                feasible=False; break
            for k in ('beds','icu','surgery'): h[k]-=g[k]
            count+=g['patients']; cost+=g['patients']*h['eta_minutes']*60
        if feasible: best=max(best,(count,-cost))
    assert opt['optimal']
    assert (inp.requirements.patient_count-opt['unassigned_patients'],-opt['patient_eta_seconds'])==best
