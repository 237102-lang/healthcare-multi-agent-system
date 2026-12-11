"""Verify research solvers against an independently enumerated feasible optimum."""
from itertools import product
from collections import Counter
import pytest
from fastapi.testclient import TestClient
from fastapi import FastAPI
from backend.h3_research_api import router
app=FastAPI(); app.include_router(router)
from backend.h3_research_api import stress_input, replan, sensitivity
from backend.agents.h3_intelligence import compare, prepare


def verify(row, data, routes, version, priorities):
    if row['assigned'] is None:
        assert not row['optimal'] and not row['assignments']
        return
    groups,caps,choices,valid=prepare(data,routes,version,priorities)
    gmap={g.group_id:g for g in groups}; used=Counter(); seen=set(); assigned=high=cost=high_cost=0
    for a in row['assignments']:
        gid,f=a['group_id'],a['facility_id']; g=gmap[gid]
        assert gid not in seen and f in choices[gid]
        seen.add(gid); assigned+=g.patient_count; high+=g.patient_count*priorities.get(gid,0); cost+=g.patient_count*valid[f].eta_s
        high_cost+=g.patient_count*priorities.get(gid,0)*valid[f].eta_s
        assert a['resource_demand']==g.resource_demand and a['eta_s']==valid[f].eta_s
        for k,n in g.resource_demand.items(): used[f,k]+=n
    assert all(n<=caps[f][k] for (f,k),n in used.items())
    assert (assigned,high,cost)==(row['assigned'],row['priority_assigned'],row['patient_eta_seconds'])
    assert high_cost==row['priority_eta_seconds']
    assert assigned+row['unassigned']==data.requirements.patient_count


def brute(data,routes,version,priorities):
    groups,caps,choices,valid=prepare(data,routes,version,priorities)
    best=(0,0,0,0)
    for combination in product(*[[None,*choices[g.group_id]] for g in groups]):
        usage=Counter(); assigned=priority=eta=high_eta=0
        for g,f in zip(groups,combination):
            if f is None: continue
            assigned+=g.patient_count; priority+=g.patient_count*priorities.get(g.group_id,0); eta+=g.patient_count*valid[f].eta_s
            high_eta+=g.patient_count*priorities.get(g.group_id,0)*valid[f].eta_s
            for k,v in g.resource_demand.items(): usage[f,k]+=v
        if all(n<=caps[f][k] for (f,k),n in usage.items()): best=max(best,(assigned,priority,-high_eta,-eta))
    return best

@pytest.mark.parametrize('size',[10,50,100,500])
def test_stress_feasibility(size):
    args=stress_input(size); result=compare(*args)
    assert result['patients']==size and len(result['rows'])==3
    for row in result['rows']: verify(row,*args)
    greedy,bb,cp=result['rows']
    def obj(r): return (r['assigned'],r['priority_assigned'],-r['priority_eta_seconds'],-r['patient_eta_seconds'])
    assert obj(bb)>=obj(greedy)
    if cp['optimal']: assert obj(cp)>=obj(bb)

@pytest.mark.parametrize('variant',range(8))
def test_exact_matches_enumeration(variant):
    data,routes,version,priorities=stress_input(10)
    raw=data.model_dump(mode='json')
    for i,s in enumerate(raw['snapshots']):
        for r in s['resources']:
            if r['resource_type']=='icu_bed': r['available']=min(r['total'],(variant+i)%4)
    data=type(data).model_validate(raw)
    priorities={g.group_id:(i+variant)%2 for i,g in enumerate(data.groups)}
    args=(data,routes,version,priorities); row=compare(*args)['rows'][1]
    assert row['optimal']; assert (row['assigned'],row['priority_assigned'],-row['priority_eta_seconds'],-row['patient_eta_seconds'])==brute(*args)


def test_cp_sat_exact_if_available():
    pytest.importorskip('ortools.sat.python.cp_model')
    args=stress_input(10); result=compare(*args); row=result['rows'][2]
    verify(row,*args); assert row['optimal']
    assert (row['assigned'],row['priority_assigned'],-row['priority_eta_seconds'],-row['patient_eta_seconds'])==brute(*args)


def test_budget_preserves_incumbent():
    args=stress_input(500); row=compare(*args,node_limit=1)['rows'][1]
    verify(row,*args); assert not row['optimal'] and row['status']=='budget_reached' and row['nodes']==1


def test_priority_is_explicit_and_affects_assignment():
    data,routes,version,priorities=stress_input(10)
    with pytest.raises(ValueError): compare(data,routes,version,{'unknown':1})
    groups=data.groups; raw=data.model_dump(mode='json')
    for s in raw['snapshots']:
        for r in s['resources']:
            if r['resource_type']=='icu_bed': r['available']=1 if s['facility_id'].endswith('01') else 0
    data=type(data).model_validate(raw)
    priority={groups[-1].group_id:1}
    row=compare(data,routes,version,priority)['rows'][1]
    assert row['assigned']==2 and row['priority_assigned']==2 and row['assignments'][0]['group_id']==groups[-1].group_id


def test_replay_changes_and_holds():
    h=replan()['history']
    assert [r['selected'] for r in h]==['HOSP-LAB-02','FAC-DEMO-01',None,'HOSP-LAB-02',None,'FAC-DEMO-01']
    assert h[0]['changed'] is False and all(x['changed'] for x in h[1:])
    assert h[1]['road_version']>h[0]['road_version'] and h[2]['decision']=='hold'
    assert h[2]['snapshot_versions']['FAC-DEMO-01']>h[1]['snapshot_versions']['FAC-DEMO-01']


def test_sensitivity_changes_winner():
    d=sensitivity(); assert len(d['sweep'])==21
    assert d['sweep'][0]['winner']=='FAC-DEMO-01' and d['sweep'][-1]['winner']=='HOSP-LAB-02'
    assert all(0<=s<=1 for row in d['sweep'] for s in row['scores'].values())

@pytest.mark.parametrize('path',['compare/10','compare/500','sensitivity','replan'])
def test_research_endpoints(path):
    response=TestClient(app).post('/h3/research/'+path)
    assert response.status_code==200; d=response.json(); assert d['simulated'] is True and d['sent_to_hub'] is False


def test_invalid_scale_rejected():
    assert TestClient(app).post('/h3/research/compare/10000').status_code==422


def test_greedy_trap_demonstrates_better_allocation():
    from backend.h3_research_api import challenge_input
    args=challenge_input(); result=compare(*args)
    greedy,bb,cp=result['rows']
    assert greedy['assigned']==2 and bb['assigned']==4 and bb['optimal']
    for row in result['rows']: verify(row,*args)
    if cp['optimal']: assert cp['assigned']==4
    assert TestClient(app).post('/h3/research/compare/trap').status_code==200
