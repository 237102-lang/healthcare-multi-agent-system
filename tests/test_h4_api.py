import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agents import h4_ambulance as agent
from backend.h4_api import router

ROOT = Path(__file__).resolve().parents[1]


def example(name):
    return json.loads((ROOT / 'contracts/examples' / f'{name}.json').read_text())


@pytest.fixture
def client(monkeypatch):
    load = agent.load_mock_data
    context = example('h4_transport_input')['context']

    def mock_load(name):
        if name != 'ambulance_capacity.json':
            return load(name)
        return [dict(resource_id='AMB-LOCAL-01', reservation_id='RES-LOCAL-01',
                     incident_id=context['incident_id'], scenario_id=context['scenario_id'],
                     capacity_patients=2, capacity_source_ref='TEST-CAPACITY', simulated=True)]

    monkeypatch.setattr(agent, 'load_mock_data', mock_load)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_status(client):
    data = client.get('/h4/status').json()
    assert data['simulated'] and not data['workflow_connected'] and not data['external_sending']


@pytest.mark.parametrize('scenario,state,reason', [
    ('normal', 'planned', None),
    ('stale_road', 'hold', 'STALE_DATA'),
    ('insufficient_capacity', 'hold', 'INSUFFICIENT_CAPACITY'),
])
def test_demo(client, scenario, state, reason):
    response = client.get(f'/h4/demo/{scenario}')
    assert response.status_code == 200
    data = response.json()
    assert data['state'] == state and data['reason_code'] == reason
    assert data['simulated'] and not data['external_sending']
    if state == 'planned':
        assert data['transport_result']['plan']['reservation']['resource_id'] == 'AMB-LOCAL-01'
    if scenario == 'stale_road':
        assert data['transport_result'] is None


def test_unknown_demo(client):
    assert client.get('/h4/demo/unknown').status_code == 422


def test_compare_routes(client):
    candidates = example('h3_candidates')
    data = dict(candidates=candidates, evidence=example('h4_route_output'),
                road_state_version=1, now=candidates['context']['test_clock'])
    result = client.post('/h4/routes/compare', json=data)
    assert result.status_code == 200
    assert result.json()['decisions'][0]['selected_route_id'] == 'ROUTE-LOCAL-01'
    data['evidence']['context']['incident_id'] = 'OTHER'
    assert client.post('/h4/routes/compare', json=data).status_code == 422


def test_transport_proposal_only(client):
    req = example('h4_transport_input')
    now = req['context']['test_clock']
    fleet = {k: req[k] for k in ('context', 'plan_id', 'plan_version')}
    fleet.update(road_state_version=1, options=[dict(resource_id='TEST-AMB', available=True,
                 capacity_patients=2, pickup_eta_s=120, source_ref='TEST',
                 observed_at=now, valid_until=req['route']['valid_until'])])
    response = client.post('/h4/transport/compare', json=dict(request=req, fleet=fleet,
                           road_state_version=1, now=now))
    assert response.status_code == 200
    assert response.json()['selected_resource_id'] == 'TEST-AMB'
    assert response.json()['reservation_confirmed'] is False
    fleet['options'][0]['simulated'] = False
    assert client.post('/h4/transport/compare', json=dict(request=req, fleet=fleet,
                       road_state_version=1, now=now)).status_code == 422
