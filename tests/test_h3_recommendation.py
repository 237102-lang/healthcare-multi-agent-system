import json
from copy import deepcopy
from pathlib import Path
import pytest
from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.schemas.internal import CandidateInput, RankingInput
from backend.workflows.graph import Binding, STAGES, make_node

ROOT = Path(__file__).resolve().parents[1]

def example(name):
    return json.loads((ROOT/'contracts'/'examples'/name).read_text(encoding='utf-8'))

def input_data():
    return example('h3_candidate_input.json')

def ranking_data():
    return example('h3_ranking_input.json')

def second_hospital(data, eta=100):
    snapshot = deepcopy(data['inputs']['snapshots'][0])
    snapshot.update(facility_id='HOSP-SECOND', location={'lat':31.54,'lon':35.11})
    data['inputs']['snapshots'].append(snapshot)
    data['candidates']['candidates'].append(dict(facility_id='HOSP-SECOND',
        location=snapshot['location'],snapshot_version=1))
    route = deepcopy(data['routes']['routes'][0])
    route.update(facility_id='HOSP-SECOND',route_id='ROUTE-SECOND',eta_s=eta)
    route['geometry'][-1] = snapshot['location']
    data['routes']['routes'].append(route)
    return snapshot

def test_candidate_fixture():
    result = select_candidates(CandidateInput.model_validate(input_data()))
    assert result.model_dump(mode='json') == example('h3_candidates.json')

def test_real_ranking_fixture():
    out = rank_hospitals(RankingInput.model_validate(ranking_data()))
    assert out.decision_state == 'proposed'
    assert out.allocations[0].facility_id == 'FAC-DEMO-01'
    assert out.allocations[0].resource_demand == {'general_bed':2,'icu_bed':1,'operating_room':1}
    assert out.unassigned_patients == 0
    assert 0 <= out.ranked_hospitals[0].score <= 1

@pytest.mark.parametrize('case', ['not_ready','stale_power','unknown_power','insufficient_power','stale_service','missing_service','insufficient_resource','stale_resource','missing_resource','future_snapshot','no_groups','empty_demand','review'])
def test_ineligible(case):
    raw = input_data(); s = raw['snapshots'][0]
    if case == 'not_ready': s['readiness']='uncertain'
    elif case == 'stale_power':
        raw['now']='2026-12-05T11:02:00+02:00'
    elif case == 'unknown_power': s['power']['supply_state']='unknown'
    elif case == 'insufficient_power': s['power']['available_kw']=1.0
    elif case == 'stale_service': s['services'][0]['valid_until']=raw['now']
    elif case == 'missing_service': s['services'].pop()
    elif case == 'insufficient_resource': s['resources'][0]['available']=1
    elif case == 'stale_resource': s['resources'][0]['valid_until']=raw['now']
    elif case == 'missing_resource': s['resources'].pop(0)
    elif case == 'future_snapshot': s['test_clock']='2026-12-05T10:43:00+02:00'
    elif case == 'no_groups': raw['groups']=[]
    elif case == 'empty_demand': raw['groups'][0]['resource_demand']={}
    elif case == 'review': raw['requirements'].update(assessment_state='needs_review',review_reasons=['Unverified'])
    result=select_candidates(CandidateInput.model_validate(raw))
    assert not result.candidates and result.exclusions

@pytest.mark.parametrize('case',['expired','old_road','changed_snapshot','changed_readiness','missing_route','route_failure','bad_origin','bad_geometry','duplicate_candidate','no_groups','missing_snapshot','duplicate_route'])
def test_rank_hold(case):
    raw=ranking_data(); r=raw['routes']['routes'][0]
    if case=='expired': r['valid_until']=raw['inputs']['now']
    elif case=='old_road': raw['current_road_state_version']=2
    elif case=='changed_snapshot': raw['inputs']['snapshots'][0]['snapshot_version']=2
    elif case=='changed_readiness': raw['inputs']['snapshots'][0]['readiness']='uncertain'
    elif case=='missing_route': raw['routes']['routes']=[]
    elif case=='route_failure': raw['routes']['failures']=[{'facility_id':r['facility_id'],'reason_code':'NO_ROUTE'}]
    elif case=='bad_origin': raw['candidates']['origin']['lat']=0.0
    elif case=='bad_geometry': r['geometry'][-1]['lat']=0.0
    elif case=='duplicate_candidate': raw['candidates']['candidates']*=2
    elif case=='no_groups': raw['inputs']['groups']=[]
    elif case=='missing_snapshot': raw['inputs']['snapshots']=[]
    elif case=='duplicate_route': raw['routes']['routes']*=2
    out=rank_hospitals(RankingInput.model_validate(raw))
    assert out.decision_state=='hold' and out.unassigned_patients==2 and not out.allocations

def test_fastest_ineligible_never_wins():
    raw=ranking_data(); snapshot=second_hospital(raw)
    snapshot['resources'][0]['available']=0
    result=rank_hospitals(RankingInput.model_validate(raw))
    assert [r.facility_id for r in result.ranked_hospitals]==['FAC-DEMO-01']
    assert any(e.facility_id=='HOSP-SECOND' for e in result.exclusions)

def test_two_hospital_ranking():
    raw=ranking_data(); second_hospital(raw)
    out=rank_hospitals(RankingInput.model_validate(raw))
    assert [r.facility_id for r in out.ranked_hospitals]==['HOSP-SECOND','FAC-DEMO-01']
    assert out.ranked_hospitals[0].score > out.ranked_hospitals[1].score

def test_equal_eta_prefers_capacity():
    raw=ranking_data(); snapshot=second_hospital(raw,eta=300)
    for r in snapshot['resources']: r['available']=r['total']
    out=rank_hospitals(RankingInput.model_validate(raw))
    assert out.ranked_hospitals[0].facility_id=='HOSP-SECOND'

def test_multiple_groups_capacity_is_aggregate():
    raw=input_data(); g=raw['groups'][0]; g['patient_count']=1
    g2=deepcopy(g); g2['group_id']='GROUP-02'; raw['groups'].append(g2)
    raw['snapshots'][0]['resources'][0]['available']=3
    assert not select_candidates(CandidateInput.model_validate(raw)).candidates

def test_no_snapshots():
    raw=input_data(); raw['snapshots']=[]
    assert not select_candidates(CandidateInput.model_validate(raw)).candidates

def test_graph_binding_contracts():
    raw=ranking_data(); context=raw['inputs']['requirements']['context']
    selected=make_node(STAGES[1],Binding(lambda _:raw['inputs'],select_candidates))({'context':context})
    assert selected['workflow_status']=='running'
    raw['candidates']=selected['candidates']
    ranked=make_node(STAGES[3],Binding(lambda _:raw,rank_hospitals))({'context':context})
    assert ranked['recommendation']['decision_state']=='proposed'
