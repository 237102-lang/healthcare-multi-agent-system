import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from backend.schemas import internal as m
EX=Path(__file__).resolve().parents[1]/'contracts/examples'
CASES={'h1_input':m.Incident,'h1_output':m.MedicalRequirements,'h2_input':m.HospitalInput,'h2_output':m.HospitalSnapshot,'h3_candidate_input':m.CandidateInput,'h3_candidates':m.CandidateSet,'h4_route_output':m.RouteSet,'h3_ranking_input':m.RankingInput,'h3_output':m.Recommendation,'h4_transport_input':m.TransportRequest,'h4_transport_output':m.TransportResult,'h5_input':m.PreparationInput,'h5_output':m.PreparationResult,'h5_reassessment':m.Reassessment}
def read(name): return json.loads((EX/f'{name}.json').read_text())
@pytest.mark.parametrize('name',CASES)
def test_examples(name):
    obj=CASES[name].model_validate(read(name)); assert CASES[name].model_validate_json(obj.model_dump_json())==obj
@pytest.mark.parametrize('field,value',[('critical_count',3),('patient_count','2'),('reliability',1.5),('unexpected',1)])
def test_bad_incident(field,value):
    d=read('h1_input'); d[field]=value
    with pytest.raises(ValidationError): m.Incident.model_validate(d)
def test_capacity():
    d=read('h2_input'); d['resources'][0]['available']=999
    with pytest.raises(ValidationError): m.HospitalInput.model_validate(d)
def test_uncertain_power():
    d=read('h2_output'); d['power'].update(supply_state='unavailable',backup_state='unknown',available_kw=None)
    with pytest.raises(ValidationError): m.HospitalSnapshot.model_validate(d)
def test_allocation_count():
    d=read('h3_output'); d['allocations'][0]['assigned_patients']=3
    with pytest.raises(ValidationError): m.Recommendation.model_validate(d)
def test_stale_route():
    d=read('h4_transport_input'); d['route']['valid_until']=d['context']['test_clock']
    with pytest.raises(ValidationError): m.TransportRequest.model_validate(d)
def test_gate_ok(): assert m.approval_gate(m.PreparationInput.model_validate(read('h5_input')))
@pytest.mark.parametrize('case',['missing','old_version','partial','unknown_count','stale_road','expired','wrong_response','wrong_facility','stale_power'])
def test_gate_blocks(case):
    d=read('h5_input')
    if case=='missing': d['approval']=None
    elif case=='old_version': d['approval']['plan_version']=2
    elif case=='partial': d['reception']['status']='partial'
    elif case=='unknown_count': d['reception']['confirmed_patient_count']=None
    elif case=='stale_road': d['current_road_state_version']=2
    elif case=='expired': d['now']='2026-12-05T10:52:00+02:00'
    elif case=='wrong_response': d['approval']['response_id']='OTHER'
    elif case=='wrong_facility': d['approval']['facility_id']='OTHER'
    elif case=='stale_power': d['current_snapshot']['power']['valid_until']='2026-12-05T10:42:00+02:00'; d['current_snapshot']['readiness']='uncertain'
    assert not m.approval_gate(m.PreparationInput.model_validate(d))
def test_dispatch_without_approval():
    d=read('h5_output'); d['approval']=None; d['state']='dispatch_requested'
    with pytest.raises(ValidationError): m.PreparationResult.model_validate(d)
def test_hold_result():
    d=read('h4_transport_output'); d.update(state='hold',plan=None,reason_code='NO_ROUTE'); m.TransportResult.model_validate(d)
    d['reason_code']=None
    with pytest.raises(ValidationError): m.TransportResult.model_validate(d)
