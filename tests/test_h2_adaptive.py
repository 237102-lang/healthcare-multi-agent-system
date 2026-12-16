from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import json
import pytest
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h2_sources import from_csv,demo_services

NOW=datetime.fromisoformat('2026-12-05T10:42:00+02:00')
ROOT=Path(__file__).resolve().parents[1]
EVENT=json.loads((ROOT/'mock_integrations/energy_events.json').read_text())[0]

@pytest.fixture
def inputs():
    return from_csv(now=NOW,services=demo_services())

@pytest.fixture
def signals(inputs):
    f={s.facility_id:dict(facility_id=s.facility_id,predicted_at=NOW-timedelta(minutes=42),target_at=NOW+timedelta(minutes=18),horizon_minutes=60,occupancy_rate=.65,model_ref='demo') for s in inputs}
    a={s.facility_id:dict(facility_id=s.facility_id,observed_at=NOW-timedelta(minutes=42),model_ref='demo',anomaly_score=.5,threshold=.6,flagged=False,advisory_only=True) for s in inputs}
    return f,a

def worker(inputs,signals):
    return AdaptiveMonitor(inputs,forecasts=signals[0],anomalies=signals[1])

def test_initial_cadence(inputs,signals):
    reports=worker(inputs,signals).initial_reports()
    assert len(reports)==10
    assert datetime.fromisoformat(reports[0]['next_check'])==NOW+timedelta(minutes=5)
    assert all(datetime.fromisoformat(r['next_check'])==NOW+timedelta(minutes=1) for r in reports[1:])
    assert all(not r['delivered'] and not r['notify'] for r in reports)

def test_poll_only_due(inputs,signals):
    w=worker(inputs,signals)
    assert w.poll(NOW+timedelta(seconds=59))==[]
    r=w.poll(NOW+timedelta(minutes=1))
    assert len(r)==9 and all(not x['notify'] for x in r)
    assert w.poll(NOW+timedelta(minutes=1))==[]

def test_event_and_duplicate(inputs,signals):
    w=worker(inputs,signals)
    r=w.apply_energy(EVENT,NOW)
    assert r['snapshot']['readiness']=='uncertain' and r['notify']==['H3','H5']
    assert r['snapshot']['snapshot_version']==2 and r['risk']['risk_level']=='high'
    assert datetime.fromisoformat(r['next_check'])==NOW+timedelta(minutes=1)
    r2=w.apply_energy(EVENT,NOW)
    assert r2['event_status']=='duplicate' and not r2['notify'] and r2['snapshot']==r['snapshot']

def test_duplicate_does_not_delay(inputs,signals):
    w=worker(inputs,signals); r=w.apply_energy(EVENT,NOW)
    r2=w.apply_energy(EVENT,NOW+timedelta(seconds=20))
    assert r2['next_check']==r['next_check']

def test_expiry_reassessment(inputs,signals):
    w=worker(inputs,signals)
    r=w.poll(NOW+timedelta(minutes=10))[0]
    assert r['snapshot']['readiness']=='uncertain' and r['notify']==['H3','H5']
    assert r['snapshot']['resources'][0]['available']==inputs[0].resources[0].available
    assert r['risk']['current_occupancy'] is None
    r2=w.poll(NOW+timedelta(minutes=11))[0]
    assert not r2['notify'] and r2['snapshot']['snapshot_version']==r['snapshot']['snapshot_version']

def test_expiry_shortens_interval(inputs,signals):
    inputs[0].resources[0].valid_until=NOW+timedelta(seconds=10)
    w=worker(inputs,signals)
    assert datetime.fromisoformat(w.initial_reports()[0]['next_check'])==NOW+timedelta(seconds=10)
    assert len(w.poll(NOW+timedelta(seconds=10)))==1

def test_signal_expiry_shortens_interval(inputs,signals):
    f,a=signals
    f[inputs[0].facility_id].update(predicted_at=NOW-timedelta(minutes=59),target_at=NOW+timedelta(minutes=1))
    w=worker(inputs,signals)
    assert datetime.fromisoformat(w.initial_reports()[0]['next_check'])==NOW+timedelta(minutes=1)
    r=w.poll(NOW+timedelta(minutes=1))[0]
    assert r['risk']['risk_level']=='indeterminate' and r['notify']==['H3','H5']
    assert r['snapshot']['snapshot_version']==1

def test_critical_cadence(inputs,signals):
    s=inputs[0]; s.readiness='unavailable'; s.alerts.append('SOURCE_FACILITY_UNAVAILABLE')
    w=worker(inputs,signals)
    assert datetime.fromisoformat(w.initial_reports()[0]['next_check'])==NOW+timedelta(seconds=30)
    assert w.poll(NOW+timedelta(seconds=30))[0]['snapshot']['readiness']=='unavailable'

def test_bad_event_atomic(inputs,signals):
    w=worker(inputs,signals); before=w.initial_reports()
    bad=deepcopy(EVENT);bad['payload']['available_kw']=-3
    with pytest.raises(ValueError): w.apply_energy(bad,NOW)
    assert w.initial_reports()==before

def test_clock_regression(inputs,signals):
    w=worker(inputs,signals); w.poll(NOW+timedelta(minutes=2))
    with pytest.raises(ValueError): w.apply_energy(EVENT,NOW)
    with pytest.raises(ValueError): w.poll(datetime(2026,12,5))

def test_report_is_detached(inputs,signals):
    w=worker(inputs,signals); r=w.initial_reports();r[0]['risk']['reasons'].append('BAD')
    assert 'BAD' not in w.initial_reports()[0]['risk']['reasons']

@pytest.mark.parametrize('intervals',[{}, {'low':0}, {'low':True,'indeterminate':120,'elevated':120,'high':60,'critical':30}])
def test_invalid_policy(inputs,intervals):
    with pytest.raises(ValueError): AdaptiveMonitor(inputs,intervals=intervals)

def test_source_negative_gate_survives_energy(inputs,signals):
    inputs[0].readiness='uncertain'; inputs[0].alerts.append('SOURCE_FACILITY_UNCERTAIN')
    w=worker(inputs,signals)
    good=deepcopy(EVENT);good['payload'].update(supply_state='available',backup_state='available',available_kw=90)
    r=w.apply_energy(good,NOW)
    assert r['snapshot']['readiness']=='uncertain' and 'SOURCE_FACILITY_UNCERTAIN' in r['snapshot']['alerts']
