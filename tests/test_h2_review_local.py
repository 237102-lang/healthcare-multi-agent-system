from datetime import timedelta
import pytest
from fastapi.testclient import TestClient
from backend.agents.h2_sources import from_csv, demo_services
from backend.h2_review_local import Review, create_app, CLOCK

@pytest.fixture
def client():
    s=from_csv(now=CLOCK, services=demo_services())
    f={x.facility_id:dict(facility_id=x.facility_id,predicted_at=CLOCK-timedelta(minutes=42),target_at=CLOCK+timedelta(minutes=18),horizon_minutes=60,occupancy_rate=.66,model_ref='test') for x in s}
    a={x.facility_id:dict(facility_id=x.facility_id,observed_at=CLOCK-timedelta(minutes=42),model_ref='test',anomaly_score=.5,threshold=.6,flagged=False,advisory_only=True) for x in s}
    return TestClient(create_app(Review(s,f,a)))

def act(c,a):
    r=c.post('/h2/review/action',json={'action':a})
    assert r.status_code==200, r.text
    return r.json()

def test_initial_integration(client):
    d=client.get('/h2/review/state').json()
    assert len(d['hospitals'])==10
    assert [x['facility_id'] for x in d['h3_candidates']['candidates']]==['FAC-DEMO-01']
    assert d['h5_fixture_gate'] is True and d['external_sending'] is False

def test_power_blocks_actual_h3_and_shared_gate(client):
    d=act(client,'power_event')
    assert d['h3_candidates']['candidates']==[] and not d['h5_fixture_gate']
    assert d['last_actions'][0]['notify']==['H3','H5']
    assert d['hospitals'][0]['snapshot']['snapshot_version']==2

def test_duplicate(client):
    first=act(client,'power_event'); second=act(client,'power_event')
    assert second['last_actions'][0]['event_status']=='duplicate'
    assert not second['last_actions'][0]['notify']
    assert first['hospitals']==second['hospitals']

def test_expiry(client):
    d=act(client,'expire_evidence')
    assert not d['h3_candidates']['candidates'] and not d['h5_fixture_gate']
    assert all(x['risk']['current_occupancy'] is None for x in d['hospitals'])

def test_reset_reproduces_initial(client):
    first=client.get('/h2/review/state').json()
    act(client,'power_event');act(client,'advance_minute');act(client,'expire_evidence')
    assert act(client,'reset')==first

def test_bad_action_unchanged(client):
    before=client.get('/h2/review/state').json()
    for body in [{'action':'dispatch'},{'action':'reset','extra':1}]:
        assert client.post('/h2/review/action',json=body).status_code==422
    assert client.get('/h2/review/state').json()==before

def test_replay_is_read_only(client):
    d=act(client,'power_event')
    assert d['simulated'] and not d['persisted'] and not d['external_sending']
    assert all(not x['delivered'] for x in d['last_actions'])

def test_html(client):
    r=client.get('/')
    assert r.status_code==200 and 'Hospital Monitoring Intelligence' in r.text
