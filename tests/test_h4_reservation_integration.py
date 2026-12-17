from datetime import timedelta
from pathlib import Path

import pytest

from backend.agents import h4_ambulance as agent
from backend.agents.h4_transport import FleetOption, FleetSnapshot, optimize_transport
from backend.schemas.internal import TransportRequest
from backend.workflows.graph import Binding, STAGES, make_node


@pytest.fixture
def req(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'contracts/examples/h4_transport_input.json'
    data = TransportRequest.model_validate_json(path.read_text())
    load = agent.load_mock_data

    def mock_load(name):
        if name != 'ambulance_capacity.json':
            return load(name)
        return [dict(resource_id='AMB-LOCAL-01', reservation_id='RES-LOCAL-01',
                     incident_id=data.context.incident_id, scenario_id=data.context.scenario_id,
                     capacity_patients=2, capacity_source_ref='TEST-CAPACITY', simulated=True)]

    monkeypatch.setattr(agent, 'load_mock_data', mock_load)
    return data


def option(req, resource_id='AMB-LOCAL-01', **changes):
    fields = dict(resource_id=resource_id, available=True, capacity_patients=2,
                  pickup_eta_s=120, source_ref='TEST-FLEET',
                  observed_at=req.context.test_clock, valid_until=req.route.valid_until)
    return FleetOption(**(fields | changes))


def fleet(req, *options, **changes):
    fields = dict(context=req.context, plan_id=req.plan_id, plan_version=req.plan_version,
                  road_state_version=req.route.road_state_version, options=list(options))
    return FleetSnapshot(**(fields | changes))


def reserve(req, evidence, **changes):
    fields = dict(fleet=evidence, current_road_state_version=req.route.road_state_version)
    return agent.reserve_transport(req, **(fields | changes))


def test_confirmed_eligible_resource(req):
    result = reserve(req, fleet(req, option(req)))
    assert result.state == 'planned'
    assert result.plan.reservation.resource_id == 'AMB-LOCAL-01'


def test_c4_may_confirm_eligible_alternative(req):
    evidence = fleet(req, option(req), option(req, 'TEST-FAST', pickup_eta_s=10))
    report = optimize_transport(req, evidence, req.route.road_state_version, req.context.test_clock)
    assert report['selected_resource_id'] == 'TEST-FAST'
    assert reserve(req, evidence).plan.reservation.resource_id == 'AMB-LOCAL-01'


def test_confirmation_outside_eligible_fleet(req):
    result = reserve(req, fleet(req, option(req, 'TEST-OTHER')))
    assert result.state == 'hold' and result.reason_code == 'CONFLICT'


def test_inconsistent_capacity_evidence(req):
    result = reserve(req, fleet(req, option(req, capacity_patients=3)))
    assert result.reason_code == 'CONFLICT'


@pytest.mark.parametrize('changes,reason', [
    ({'capacity_patients': None}, 'INSUFFICIENT_CAPACITY'),
    ({'capacity_patients': 1}, 'INSUFFICIENT_CAPACITY'),
    ({'available': False}, 'SERVICE_UNAVAILABLE'),
])
def test_ineligible_fleet_holds(req, changes, reason):
    assert reserve(req, fleet(req, option(req, **changes))).reason_code == reason


def test_changed_road(req):
    result = reserve(req, fleet(req, option(req)), current_road_state_version=req.route.road_state_version+1)
    assert result.reason_code == 'STALE_DATA'


def test_missing_current_version(req):
    assert agent.reserve_transport(req, fleet=fleet(req, option(req))).reason_code == 'INVALID_INPUT'


def test_fleet_expiry_limits_plan(req):
    end = req.context.test_clock + timedelta(minutes=2)
    result = reserve(req, fleet(req, option(req, valid_until=end)))
    assert result.plan.valid_until == end


def test_ack_not_confirmation(req, monkeypatch):
    load = agent.load_mock_data

    def mock_load(name):
        rows = load(name)
        return [m for m in rows if not (m.get('status') == 'completed' and
                m.get('payload', {}).get('task_type') == 'emergency.resource.reserve')] if name == 'phase1_expected_trace.json' else rows

    monkeypatch.setattr(agent, 'load_mock_data', mock_load)
    assert reserve(req, fleet(req, option(req))).reason_code == 'TIMEOUT'


def test_coordinator_binding(req):
    stage = next(s for s in STAGES if s.name == 'reserve_transport')
    evidence = fleet(req, option(req))
    binding = Binding(lambda state: req, lambda data: reserve(data, evidence))
    out = make_node(stage, binding)({'context': req.context.model_dump(mode='json')})
    assert out['workflow_status'] == 'running'
    assert out['transport_result']['state'] == 'planned'


def run_bound(name, bindings, state):
    stage = next(s for s in STAGES if s.name == name)
    return make_node(stage, bindings[name])(state)


@pytest.mark.parametrize('offset', [0, 1])
def test_shared_route_binding(req, offset):
    from backend.schemas.internal import CandidateSet
    path = Path(__file__).resolve().parents[1] / 'contracts/examples/h3_candidates.json'
    candidates = CandidateSet.model_validate_json(path.read_text())
    bindings = agent.h4_bindings(lambda state: req,
        current_road_state_version=req.route.road_state_version + offset)
    state = {'context': candidates.context.model_dump(mode='json'),
             'candidates': candidates.model_dump(mode='json')}
    out = run_bound('fetch_routes', bindings, state)
    assert out['workflow_status'] == ('hold' if offset else 'running')
    if offset:
        assert out['route_options']['failures'][0]['reason_code'] == 'STALE_DATA'
    else:
        assert out['route_options']['routes'][0]['route_id'] == req.route.route_id


@pytest.mark.parametrize('offset', [0, 1])
def test_shared_reservation_binding(req, offset):
    bindings = agent.h4_bindings(lambda state: state['transport_request'],
        current_road_state_version=req.route.road_state_version + offset,
        read_fleet=lambda data: fleet(data, option(data)))
    out = run_bound('reserve_transport', bindings, {
        'context': req.context.model_dump(mode='json'),
        'transport_request': req.model_dump(mode='json')})
    assert out['workflow_status'] == ('hold' if offset else 'running')
    assert out['transport_result']['state'] == ('hold' if offset else 'planned')
    if offset:
        assert out['transport_result']['reason_code'] == 'STALE_DATA'


def test_shared_binding_missing_fleet_holds(req):
    bindings = agent.h4_bindings(lambda state: req,
        current_road_state_version=req.route.road_state_version,
        read_fleet=lambda data: None)
    out = run_bound('reserve_transport', bindings, {'context': req.context.model_dump(mode='json')})
    assert out['workflow_status'] == 'hold'
    assert out['transport_result']['reason_code'] == 'SERVICE_UNAVAILABLE'
