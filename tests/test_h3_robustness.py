"""H3 V0.7 resilience regression tests. No DB, Hub, or real reservation.

HTTP persistence is deliberately substituted in API tests; PostgreSQL
transaction/idempotency behavior requires separate database integration tests.
"""
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from backend import h3_events
from backend.h3_api import scenario_input


def initial_event():
    data, routes, version = scenario_input('ranking')
    return h3_events.EvidenceEvent(
        event_id=uuid4(), sequence=1, source='coordinator',
        inputs=data, routes=routes, road_version=version,
    )


def next_raw(previous):
    raw = previous['evidence']
    raw = deepcopy(raw)
    raw.update(event_id=str(uuid4()), sequence=raw['sequence'] + 1)
    return raw


def apply(raw, previous):
    return h3_events.transition(h3_events.EvidenceEvent.model_validate(raw), previous)


def assert_hold(result):
    assert result['decision'] == 'hold'
    assert result['selected'] is None
    rec = result['recommendation']
    assert not rec['allocations'] and not rec['ranked_hospitals']
    assert rec['unassigned_patients'] == rec['patient_count'] == 2
    assert rec['reason']
    assert result['simulated'] and not result['sent_to_hub']


def test_road_closure_then_reopening_recovers():
    event = initial_event()
    first = h3_events.transition(event)
    assert first['selected'] == 'HOSP-LAB-02'
    raw = next_raw(first)
    raw['source'] = 'H4'
    raw['road_version'] += 1
    raw['routes']['routes'] = []
    raw['routes']['failures'] = [dict(facility_id=s.facility_id, reason_code='NO_ROUTE')
                                for s in event.inputs.snapshots]
    second = apply(raw, first)
    assert_hold(second)
    raw = next_raw(second)
    raw['road_version'] += 1
    raw['routes']['routes'] = event.routes.model_dump(mode='json')['routes']
    raw['routes']['failures'] = []
    for route in raw['routes']['routes']:
        route['road_state_version'] = raw['road_version']
    third = apply(raw, second)
    assert third['decision'] == 'proposed' and third['selected'] == first['selected']
    assert third['previous'] is None and third['sequence'] == 3


@pytest.mark.parametrize('failure', ['power_unknown', 'icu_empty', 'service_unavailable'])
def test_evidence_failure_and_new_version_recovery(failure):
    event = initial_event()
    first = h3_events.transition(event)
    raw = next_raw(first)
    raw['source'] = 'H2'
    for snapshot in raw['inputs']['snapshots']:
        snapshot['snapshot_version'] += 1
        if failure == 'power_unknown':
            snapshot['power'].update(supply_state='unknown', available_kw=None)
        elif failure == 'icu_empty':
            next(r for r in snapshot['resources'] if r['resource_type']=='icu_bed')['available'] = 0
        else:
            next(s for s in snapshot['services'] if s['care_need']=='emergency_surgery')['readiness'] = 'unavailable'
    second = apply(raw, first)
    assert_hold(second)
    assert len(second['recommendation']['exclusions']) == 2
    restored = next_raw(second)
    restored['inputs']['snapshots'] = event.inputs.model_dump(mode='json')['snapshots']
    for snapshot in restored['inputs']['snapshots']:
        snapshot['snapshot_version'] += 2
    third = apply(restored, second)
    assert third['decision'] == 'proposed' and third['selected'] == first['selected']
    assert all(s['snapshot_version']==3 for s in third['snapshot_highwater'].values())


def test_removed_hospital_cannot_return_with_stale_version():
    event = initial_event()
    first = h3_events.transition(event)
    raw = next_raw(first)
    raw['inputs']['snapshots'][1]['snapshot_version'] = 2
    second = apply(raw, first)
    raw = next_raw(second)
    raw['inputs']['snapshots'].pop(1)
    third = apply(raw, second)
    assert third['selected'] == 'FAC-DEMO-01'
    assert third['snapshot_highwater']['HOSP-LAB-02']['snapshot_version'] == 2
    raw = next_raw(third)
    raw['inputs']['snapshots'].append(event.inputs.model_dump(mode='json')['snapshots'][1])
    before = deepcopy(third)
    with pytest.raises(ValueError, match='Stale or modified'):
        apply(raw, third)
    assert third == before
    raw['inputs']['snapshots'][-1]['snapshot_version'] = 3
    fourth = apply(raw, third)
    assert fourth['selected'] == 'HOSP-LAB-02'


@pytest.mark.parametrize('invalid', ['sequence_gap', 'road_rollback', 'clock_rollback', 'same_version_mutation', 'context_change'])
def test_invalid_update_does_not_mutate_previous_and_valid_retry_works(invalid):
    event = initial_event()
    first = h3_events.transition(event)
    raw = next_raw(first)
    raw['road_version'] += 1
    raw['inputs']['now'] = (event.inputs.now + timedelta(seconds=1)).isoformat()
    for route in raw['routes']['routes']:
        route['road_state_version'] = raw['road_version']
    previous = apply(raw, first)
    good = next_raw(previous)
    bad = deepcopy(good)
    if invalid == 'sequence_gap':
        bad['sequence'] += 1
    elif invalid == 'road_rollback':
        bad['road_version'] -= 1
    elif invalid == 'clock_rollback':
        bad['inputs']['now'] = event.inputs.now.isoformat()
    elif invalid == 'same_version_mutation':
        bad['inputs']['snapshots'][0]['resources'][0]['available'] -= 1
    else:
        for context in (bad['inputs']['requirements']['context'], bad['routes']['context']):
            context['incident_id'] = 'INC-DIFFERENT'
    before = deepcopy(previous)
    with pytest.raises(ValueError):
        apply(bad, previous)
    assert previous == before
    recovered = apply(good, previous)
    assert recovered['sequence'] == 3 and recovered['selected'] == previous['selected']


def test_expiry_boundary_is_fail_closed():
    event = initial_event()
    first = h3_events.transition(event)
    raw = next_raw(first)
    raw['inputs']['now'] = raw['routes']['routes'][0]['valid_until']
    second = apply(raw, first)
    assert_hold(second)


def test_event_hash_is_deterministic_and_payload_sensitive():
    event = initial_event()
    raw = event.model_dump(mode='json')
    reordered = dict(reversed(list(raw.items())))
    assert h3_events.payload_hash(event) == h3_events.payload_hash(h3_events.EvidenceEvent.model_validate(reordered))
    raw['source'] = 'H4'
    assert h3_events.payload_hash(event) != h3_events.payload_hash(h3_events.EvidenceEvent.model_validate(raw))


@pytest.fixture
def event_client(monkeypatch):
    app = FastAPI()
    app.include_router(h3_events.router)
    token = 'synthetic-test-token-not-a-real-secret-0000'
    monkeypatch.setenv('H3_EVENT_TOKEN', token)
    with TestClient(app) as client:
        yield client, {'X-H3-Event-Token': token}


@pytest.mark.parametrize('malformed', ['broken_json', 'bad_capacity', 'wrong_context', 'unknown_field'])
def test_http_rejects_bad_payload_before_persistence_then_accepts_valid(event_client, monkeypatch, malformed):
    client, headers = event_client
    calls = []
    def simulated_persist(event):
        calls.append(event.event_id)
        return {**h3_events.transition(event), 'persisted': False}
    monkeypatch.setattr(h3_events, 'persist', simulated_persist)
    raw = initial_event().model_dump(mode='json')
    bad = deepcopy(raw)
    if malformed == 'broken_json':
        res = client.post('/h3/events', content='{"sequence":', headers={**headers,'Content-Type':'application/json'})
    else:
        if malformed == 'bad_capacity':
            bad['inputs']['snapshots'][0]['resources'][0]['available'] = -1
        elif malformed == 'wrong_context':
            bad['routes']['context']['incident_id'] = 'INC-WRONG'
        else:
            bad['unexpected'] = True
        res = client.post('/h3/events', json=bad, headers=headers)
    assert res.status_code == 422 and res.json()['detail']
    assert calls == []
    res = client.post('/h3/events', json=raw, headers=headers)
    assert res.status_code == 200 and res.json()['decision'] == 'proposed'
    assert len(calls) == 1 and not res.json()['persisted']


def test_http_db_failure_is_503_then_retry_succeeds_with_stub(event_client, monkeypatch):
    client, headers = event_client
    raw = initial_event().model_dump(mode='json')
    def unavailable(event):
        raise SQLAlchemyError('synthetic database failure')
    monkeypatch.setattr(h3_events, 'persist', unavailable)
    res = client.post('/h3/events', json=raw, headers=headers)
    assert res.status_code == 503
    assert 'Decision audit unavailable' in res.json()['detail']
    assert 'synthetic database failure' not in res.text
    monkeypatch.setattr(h3_events, 'persist', lambda event: {**h3_events.transition(event), 'persisted': False})
    res = client.post('/h3/events', json=raw, headers=headers)
    assert res.status_code == 200 and res.json()['decision'] == 'proposed'
    assert not res.json()['persisted']


def test_http_conflict_returns_409(event_client, monkeypatch):
    client, headers = event_client
    raw = initial_event().model_dump(mode='json')
    raw['sequence'] = 2
    monkeypatch.setattr(h3_events, 'persist', lambda event: h3_events.transition(event))
    res = client.post('/h3/events', json=raw, headers=headers)
    assert res.status_code == 409 and 'First sequence' in res.json()['detail']
