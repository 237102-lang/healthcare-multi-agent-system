import json
from pathlib import Path
import pytest
from backend.workflows.graph import STAGES, Binding, make_node, build_graph, workflow_status

ROOT = Path(__file__).resolve().parents[1]
def fixture(name):
    return json.loads((ROOT/'contracts'/'examples'/name).read_text(encoding='utf-8'))

def test_missing_binding_stops():
    assert make_node(STAGES[0],None)({}) == {'workflow_status':'waiting_for_agent','blocked_at':'assess'}

def test_h1_binding_contract():
    incident=fixture('h1_input.json')
    result=make_node(STAGES[0],Binding(lambda s:s['incident'],lambda x:fixture('h1_output.json')))({'context':incident['context'],'incident':incident})
    assert result['workflow_status']=='running'
    assert result['medical_requirements']['patient_count']==2

def test_context_mismatch_rejected():
    incident=fixture('h1_input.json'); output=fixture('h1_output.json'); output['context']['incident_id']='OTHER'
    with pytest.raises(ValueError,match='Output context mismatch'):
        make_node(STAGES[0],Binding(lambda s:s['incident'],lambda x:output))({'context':incident['context'],'incident':incident})

def test_needs_review_holds():
    incident=fixture('h1_input.json'); output=fixture('h1_output.json'); output.update(assessment_state='needs_review',review_reasons=['Review evidence'])
    result=make_node(STAGES[0],Binding(lambda s:s['incident'],lambda x:output))({'context':incident['context'],'incident':incident})
    assert result['workflow_status']=='hold'

def test_status_does_not_claim_agents():
    assert not workflow_status()['agents_bound']
    assert not workflow_status()['external_sending']

def test_graph_compiles_and_stops():
    pytest.importorskip('langgraph.graph')
    incident=fixture('h1_input.json')
    result=build_graph().invoke({'context':incident['context'],'incident':incident})
    assert result['workflow_status']=='waiting_for_agent'
    assert result['blocked_at']=='assess'
