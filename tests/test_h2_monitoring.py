from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from backend.agents.h2_monitoring import monitor
from backend.agents.h3_recommendation import select_candidates
from backend.schemas.internal import HospitalInput, CandidateInput

NOW = datetime.fromisoformat('2026-12-05T10:42:00+02:00')


@pytest.fixture
def raw():
    e = dict(source_ref='SYNTHETIC-H2-TEST', observed_at=NOW,
             valid_until=NOW + timedelta(minutes=20))
    return dict(facility_id='FAC-DEMO-01', location=dict(lat=31.53, lon=35.1),
                facility_group='HOSPITALS-DEMO', critical_kw=30.0, test_clock=NOW,
                resources=[dict(**e, resource_type='general_bed', total=60, available=23)],
                services=[dict(**e, care_need='emergency_department', readiness='ready')],
                power=dict(**e, supply_state='available', backup_state='available', available_kw=90.0))


def run(raw, **kw):
    return monitor(HospitalInput.model_validate(raw), **kw)


def test_ready_preserves_evidence_and_version(raw):
    original = deepcopy(raw)
    x = run(raw, snapshot_version=7)
    assert x.readiness == 'ready' and x.snapshot_version == 7
    assert x.forecast is None and x.alerts == []
    assert x.resources[0].available == 23 and x.power.available_kw == 90
    assert x.resources[0].source_ref == raw['resources'][0]['source_ref']
    assert raw == original
    assert x == run(raw, snapshot_version=7)


@pytest.mark.parametrize('supply,backup,kw,expected,alert', [
    ('unavailable','unknown',None,'uncertain','BACKUP_NOT_CONFIRMED'),
    ('unavailable','unknown',90.0,'uncertain','BACKUP_NOT_CONFIRMED'),
    ('unavailable','unavailable',0.0,'unavailable','SUPPLY_AND_BACKUP_UNAVAILABLE'),
    ('unknown','available',90.0,'uncertain','SUPPLY_UNKNOWN'),
    ('limited','available',15.0,'uncertain','POWER_BELOW_CRITICAL_LOAD'),
    ('available','available',None,'uncertain','POWER_CAPACITY_UNKNOWN'),
    ('available','available',0.0,'uncertain','POWER_BELOW_CRITICAL_LOAD'),
    ('unavailable','available',None,'uncertain','POWER_CAPACITY_UNKNOWN'),
    ('unavailable','available',30.0,'ready','BACKUP_DEPENDENT'),
    ('limited','available',40.0,'ready','BACKUP_DEPENDENT'),
    ('available','unknown',30.0,'ready',None),
])
def test_power(raw,supply,backup,kw,expected,alert):
    raw['power'].update(supply_state=supply, backup_state=backup, available_kw=kw)
    x = run(raw)
    assert x.readiness == expected
    assert x.power.supply_state == supply  # zero kW does not infer an outage
    if alert:
        assert alert in x.alerts


@pytest.mark.parametrize('kind', ['power','resources','services'])
@pytest.mark.parametrize('future', [False,True])
def test_evidence_window(raw,kind,future):
    e = raw[kind] if kind == 'power' else raw[kind][0]
    if future:
        e['observed_at'] = NOW + timedelta(seconds=1)
    else:
        e['valid_until'] = NOW  # expiry is exclusive
    assert run(raw).readiness == 'uncertain'


@pytest.mark.parametrize('kind', ['resources','services'])
def test_missing_evidence(raw,kind):
    raw[kind] = []
    assert run(raw).readiness == 'uncertain'


def test_no_service_inference_from_beds(raw):
    raw['services'][0]['readiness'] = 'uncertain'
    assert run(raw).readiness == 'uncertain'


def test_all_services_unavailable(raw):
    raw['services'][0]['readiness'] = 'unavailable'
    assert run(raw).readiness == 'unavailable'


def test_partial_services_and_depleted_resource_are_reported(raw):
    raw['services'].append(dict(raw['services'][0], care_need='icu_bed', readiness='unavailable'))
    raw['resources'][0]['available'] = 0
    x = run(raw)
    assert x.readiness == 'ready'  # other explicit service remains operational
    assert 'SERVICE_UNAVAILABLE:icu_bed' in x.alerts
    assert 'RESOURCE_DEPLETED:general_bed' in x.alerts
    assert x.resources[0].available == 0


@pytest.mark.parametrize('kind',['resources','services'])
def test_duplicate_rejected(raw,kind):
    raw[kind].append(deepcopy(raw[kind][0]))
    with pytest.raises(ValidationError):
        run(raw)


def test_impossible_capacity_rejected(raw):
    raw['resources'][0]['available'] = 61
    with pytest.raises(ValidationError):
        run(raw)


def test_mutated_model_revalidated(raw):
    x = HospitalInput.model_validate(raw)
    x.resources.append(x.resources[0])
    with pytest.raises(ValidationError):
        monitor(x)


@pytest.mark.parametrize('version',[0,-1,True])
def test_invalid_version(raw,version):
    with pytest.raises(ValidationError):
        run(raw,snapshot_version=version)


@pytest.mark.parametrize('outage,available,expected',[(False,23,True),(True,23,False),(False,0,False)])
def test_h3_consumes_snapshot(raw,outage,available,expected):
    raw['resources'][0]['available'] = available
    if outage:
        raw['power'].update(supply_state='unavailable',backup_state='unknown',available_kw=None)
    snapshot = run(raw)
    req = dict(context=dict(incident_id='INC-H2-TEST',correlation_id='b9f9dfbc-d9b0-4539-8549-991651f6800b',scenario_id='SCN-H2-TEST',test_clock=NOW),
               location=dict(lat=31.529,lon=35.098),patient_count=2,critical_count=0,
               care_needs=['emergency_department'],assessment_state='structured',source_ref='SYNTHETIC')
    inp = CandidateInput(requirements=req,snapshots=[snapshot],now=NOW,
                         groups=[dict(group_id='G1',patient_count=2,care_needs=['emergency_department'],resource_demand={'general_bed':2},source_ref='SYNTHETIC')])
    result = select_candidates(inp)
    assert bool(result.candidates) is expected
    assert bool(result.exclusions) is not expected
