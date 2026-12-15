from datetime import datetime, timedelta
import pytest
from pydantic import ValidationError
from backend.schemas.internal import HospitalInput
from backend.agents.h2_monitoring import monitor
from backend.agents.h2_risk import assess_risk

NOW = datetime.fromisoformat('2026-12-05T10:42:00+02:00')

@pytest.fixture
def snapshot():
    e=dict(source_ref='SYNTHETIC',observed_at=NOW,valid_until=NOW+timedelta(minutes=10))
    return monitor(HospitalInput(facility_id='FAC-DEMO-01',location={'lat':31.53,'lon':35.1},
        facility_group='HOSPITALS-DEMO',critical_kw=30.,test_clock=NOW,
        resources=[dict(**e,resource_type='general_bed',total=60,available=23)],
        services=[dict(**e,care_need='emergency_department',readiness='ready')],
        power=dict(**e,supply_state='available',backup_state='available',available_kw=90.)))

@pytest.fixture
def forecast():
    return dict(facility_id='FAC-DEMO-01',predicted_at=NOW-timedelta(minutes=42),
        target_at=NOW+timedelta(minutes=18),horizon_minutes=60,occupancy_rate=.64,model_ref='gradient_boosting')

@pytest.fixture
def anomaly():
    return dict(facility_id='FAC-DEMO-01',observed_at=NOW-timedelta(minutes=42),model_ref='isolation_forest',
        anomaly_score=.5,threshold=.61,flagged=False,advisory_only=True)


def test_low_risk_with_complete_evidence(snapshot,forecast,anomaly):
    before=snapshot.model_dump()
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['risk_level']=='low' and r['predictive_complete'] and r['score']==0
    assert r['current_occupancy']==1-23/60 and r['confirmed_readiness']=='ready'
    assert r['advisory_only'] and snapshot.model_dump()==before
    assert r==assess_risk(snapshot,forecast,anomaly)


def test_forecast_raises_risk_not_readiness(snapshot,forecast,anomaly):
    forecast['occupancy_rate']=.97
    before=snapshot.model_dump()
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['risk_level']=='high' and r['score']==60 and r['confirmed_readiness']=='ready'
    assert 'PREDICTED_NEAR_FULL' in r['reasons'] and snapshot.model_dump()==before


def test_anomaly_review(snapshot,forecast,anomaly):
    anomaly.update(anomaly_score=.8,flagged=True)
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['risk_level']=='elevated' and 'ML_ANOMALY_REVIEW' in r['reasons']
    assert r['confirmed_readiness']=='ready'

@pytest.mark.parametrize('state,score',[('uncertain',60),('unavailable',90)])
def test_readiness_floor(snapshot,forecast,anomaly,state,score):
    snapshot.readiness=state
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['score']>=score and r['confirmed_readiness']==state

@pytest.mark.parametrize('signal',['forecast','anomaly','both'])
def test_missing_model_signals(snapshot,forecast,anomaly,signal):
    r=assess_risk(snapshot,None if signal in ('forecast','both') else forecast,None if signal in ('anomaly','both') else anomaly)
    assert not r['predictive_complete'] and r['risk_level']=='indeterminate'
    assert r['missing_evidence']

@pytest.mark.parametrize('offset',[-60,1])
def test_forecast_time_boundaries(snapshot,forecast,anomaly,offset):
    forecast['predicted_at']=NOW+timedelta(minutes=offset)
    forecast['target_at']=forecast['predicted_at']+timedelta(hours=1)
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['forecast'] is None and 'CURRENT_FORECAST' in r['missing_evidence']

@pytest.mark.parametrize('offset',[-60,1])
def test_anomaly_time_boundaries(snapshot,forecast,anomaly,offset):
    anomaly['observed_at']=NOW+timedelta(minutes=offset)
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['anomaly'] is None and 'CURRENT_ANOMALY_SIGNAL' in r['missing_evidence']

@pytest.mark.parametrize('which',['forecast','anomaly'])
def test_cross_facility_rejected(snapshot,forecast,anomaly,which):
    (forecast if which=='forecast' else anomaly)['facility_id']='WRONG'
    with pytest.raises(ValueError,match='facility mismatch'): assess_risk(snapshot,forecast,anomaly)

@pytest.mark.parametrize('bad',[float('nan'),-0.1,1.1])
def test_invalid_rate(snapshot,forecast,anomaly,bad):
    forecast['occupancy_rate']=bad
    with pytest.raises(ValidationError): assess_risk(snapshot,forecast,anomaly)


def test_bad_anomaly_flag(snapshot,forecast,anomaly):
    anomaly['flagged']=True
    with pytest.raises(ValidationError): assess_risk(snapshot,forecast,anomaly)


def test_stale_capacity_not_replaced_by_prediction(snapshot,forecast,anomaly):
    snapshot.resources[0].valid_until=NOW
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['current_occupancy'] is None and r['risk_level']=='high'
    assert 'CURRENT_GENERAL_BED_CAPACITY' in r['missing_evidence']


def test_depleted_resources(snapshot,forecast,anomaly):
    snapshot.resources[0].available=0
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['factors']['capacity']==30 and 'RESOURCE_DEPLETED:general_bed' in r['reasons']


def test_score_bounded_and_power_risk(snapshot,forecast,anomaly):
    snapshot.resources[0].available=0
    snapshot.power.available_kw=10.
    forecast['occupancy_rate']=1.
    anomaly.update(anomaly_score=.8,flagged=True)
    r=assess_risk(snapshot,forecast,anomaly)
    assert r['score']==100 and r['risk_level']=='critical'
    assert r['factors']['power']==20 and snapshot.power.supply_state=='available'
