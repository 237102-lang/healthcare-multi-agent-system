"""H3 integration lab: real H1/H3, synthetic H2/H4, no reservations or dispatch."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from backend.agents.h1_intake import assess
from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.workflows.graph import Binding, build_graph

EXAMPLES = Path(__file__).resolve().parents[1] / 'contracts' / 'examples'


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding='utf-8'))


@pytest.fixture(autouse=True)
def mock_h1_llm(monkeypatch, tmp_path):
    from backend.agents import h1_llm
    from backend.agents.h1_llm import LLMExtraction

    def mock_extract(text):
        assert text == (
            "Synthetic assessment: 2 patients, 1 critical; "
            "emergency department, ICU bed and emergency surgery "
            "explicitly required."
        )
        return LLMExtraction(
            patient_count=2,
            critical_count=1,
            care_needs=[
                "emergency_department",
                "icu_bed",
                "emergency_surgery"
            ],
            ambiguous=False
        )

    monkeypatch.setattr(h1_llm, "extract_llm", mock_extract)
    monkeypatch.setenv(
        "H1_MEMORY_PATH",
        str(tmp_path / "h1_memory.db")
    )



def scenario(*, review=False, no_capacity=False, no_routes=False,
             stale_route=False, second_eta=None):
    incident = load('h1_input.json')
    inputs = load('h3_candidate_input.json')
    route_fixture = load('h4_route_output.json')
    if review:
        incident['care_needs'] = []
        incident['report_text'] = None
    if no_capacity:
        for resource in inputs['snapshots'][0]['resources']:
            if resource['resource_type'] == 'icu_bed':
                resource['available'] = 0
    if stale_route:
        route_fixture['routes'][0]['road_state_version'] = 0
    if second_eta is not None:
        snapshot = deepcopy(inputs['snapshots'][0])
        snapshot['facility_id'] = 'FAC-DEMO-02'
        snapshot['location'] = {'lat': 31.531, 'lon': 35.101}
        inputs['snapshots'].append(snapshot)
        route = deepcopy(route_fixture['routes'][0])
        route['facility_id'] = snapshot['facility_id']
        route['route_id'] = 'ROUTE-LOCAL-02'
        route['geometry'][-1] = deepcopy(snapshot['location'])
        route['eta_s'] = second_eta
        route_fixture['routes'].append(route)

    def candidate_input(state):
        # H1 output is consumed, not replaced by the canned requirements.
        result = deepcopy(inputs)
        result['requirements'] = state['medical_requirements']
        return result

    def mock_routes(candidates):
        allowed = {c.facility_id for c in candidates.candidates}
        return {
            'context': candidates.context.model_dump(mode='json'),
            'routes': [] if no_routes else [
                deepcopy(r) for r in route_fixture['routes']
                if r['facility_id'] in allowed
            ],
            'failures': [],
        }

    bindings = {
        'assess': Binding(lambda state: state['incident'], assess),
        'select_candidates': Binding(candidate_input, select_candidates),
        'fetch_routes': Binding(lambda state: state['candidates'], mock_routes),
        'rank_hospitals': Binding(lambda state: {
            'inputs': candidate_input(state),
            'candidates': state['candidates'],
            'routes': state['route_options'],
            'current_road_state_version': 1,
        }, rank_hospitals),
        # Deliberately no transport or preparation bindings.
    }
    return build_graph(bindings).invoke({
        'context': incident['context'], 'incident': incident,
    })


def test_real_h3_workflow_proposes_without_reserving():
    result = scenario()
    rec = result['recommendation']
    assert result['medical_requirements']['assessment_state'] == 'structured'
    assert result['medical_requirements']['patient_count'] == 2
    assert result['candidates']['candidates'][0]['facility_id'] == 'FAC-DEMO-01'
    assert rec['decision_state'] == 'proposed'
    assert rec['allocations'][0]['facility_id'] == 'FAC-DEMO-01'
    assert rec['allocations'][0]['assigned_patients'] == 2
    assert rec['unassigned_patients'] == 0
    assert rec['context'] == result['medical_requirements']['context']
    assert result['workflow_status'] == 'waiting_for_agent'
    assert result['blocked_at'] == 'reserve_transport'
    assert 'transport_result' not in result
    assert 'preparation_result' not in result


def test_review_stops_before_h3():
    result = scenario(review=True)
    assert result['workflow_status'] == 'hold'
    assert result['blocked_at'] == 'assess'
    assert 'candidates' not in result
    assert 'recommendation' not in result


def test_insufficient_icu_stops_at_h3_selection():
    result = scenario(no_capacity=True)
    assert result['workflow_status'] == 'hold'
    assert result['blocked_at'] == 'select_candidates'
    assert result['candidates']['candidates'] == []
    assert any('icu_bed' in e['reason'] for e in result['candidates']['exclusions'])
    assert 'route_options' not in result
    assert 'recommendation' not in result


def test_no_route_stops_before_ranking():
    result = scenario(no_routes=True)
    assert result['workflow_status'] == 'hold'
    assert result['blocked_at'] == 'fetch_routes'
    assert 'recommendation' not in result


def test_stale_route_is_rejected_by_h3_ranking():
    result = scenario(stale_route=True)
    assert result['workflow_status'] == 'hold'
    assert result['blocked_at'] == 'rank_hospitals'
    rec = result['recommendation']
    assert rec['decision_state'] == 'hold'
    assert rec['allocations'] == []
    assert rec['unassigned_patients'] == 2
    assert 'transport_result' not in result


@pytest.mark.parametrize('eta, winner', [(60, 'FAC-DEMO-02'), (900, 'FAC-DEMO-01')])
def test_h3_ranks_two_hospitals_using_actual_eta(eta, winner):
    result = scenario(second_eta=eta)
    rec = result['recommendation']
    assert rec['decision_state'] == 'proposed'
    assert len(rec['ranked_hospitals']) == 2
    assert rec['ranked_hospitals'][0]['facility_id'] == winner
    assert rec['allocations'][0]['facility_id'] == winner
    assert result['blocked_at'] == 'reserve_transport'
