from pathlib import Path
import numpy as np
import pandas as pd
import pytest
from backend.agents.h2_forecasting import (FEATURES, HOUR, validate_history, feature_rows, chronological_split, train_compare, forecast_latest, predict_rate)

ROOT=Path(__file__).resolve().parents[1]
@pytest.fixture(scope='module')
def raw():
    return pd.read_csv(ROOT/'datasets/hospital_history.csv')

def test_actual_history(raw):
    d=validate_history(raw)
    assert len(d)==21600 and d.facility_id.nunique()==10
    assert d.groupby('facility_id').observed_at.diff().dropna().eq(HOUR).all()

@pytest.mark.parametrize('change',['duplicate','missing','capacity','accounting','rate','naive','negative','fractional','nonfinite'])
def test_invalid_history(raw,change):
    d=raw.iloc[:30].copy()
    if change=='duplicate': d=pd.concat([d,d.iloc[:1]])
    elif change=='missing': d.loc[0,'admissions']=np.nan
    elif change=='capacity': d.loc[0,'total_beds']=0
    elif change=='accounting': d.loc[0,'available_beds']=999
    elif change=='rate': d.loc[0,'occupancy_rate']=.01
    elif change=='naive': d.loc[0,'observed_at']='2026-09-06T11:00:00'
    elif change=='negative': d.loc[0,'discharges']=-1
    elif change=='fractional':
        d['admissions']=d.admissions.astype(float);d.loc[0,'admissions']=.5
    elif change=='nonfinite': d.loc[0,'occupancy_rate']=np.inf
    with pytest.raises(ValueError): validate_history(d)

def test_target_and_lags(raw):
    d=feature_rows(raw.iloc[:80])
    orig=validate_history(raw.iloc[:80])
    first=d.iloc[0]
    assert first.observed_at==orig.iloc[23].observed_at
    assert first.target==orig.iloc[24].rate
    assert first.lag23==orig.iloc[0].rate
    assert first.mean24==pytest.approx(orig.iloc[:24].rate.mean())
    assert pd.isna(d.iloc[-1].target)

def test_no_future_features(raw):
    d=raw.iloc[:100].copy()
    full=feature_rows(d)
    cutoff=pd.to_datetime(d.iloc[60].observed_at,utc=True)
    truncated=feature_rows(d.iloc[:61])
    pd.testing.assert_frame_equal(full.loc[full.observed_at<=cutoff,FEATURES].reset_index(drop=True),truncated[FEATURES])
    assert pd.isna(truncated.iloc[-1].target)

def test_gap_does_not_bridge(raw):
    d=raw.iloc[:100].drop(index=40)
    rows=feature_rows(d)
    assert len(rows)==(40-23)+(59-23)
    before=pd.to_datetime(d.loc[39,'observed_at'],utc=True)
    assert pd.isna(rows.loc[rows.observed_at==before,'target'].iloc[0])

def test_facilities_independent(raw):
    d=raw.groupby('facility_id').head(40)
    rows=feature_rows(d)
    for fid,group in d.groupby('facility_id'):
        pd.testing.assert_frame_equal(rows.loc[rows.facility_id==fid,FEATURES].reset_index(drop=True),feature_rows(group)[FEATURES])

def test_global_temporal_split(raw):
    a,b,c=chronological_split(feature_rows(raw))
    assert a.target_at.max()<b.observed_at.min()
    assert b.target_at.max()<c.observed_at.min()
    assert all(x.facility_id.nunique()==10 for x in (a,b,c))

@pytest.fixture(scope='module')
def trained(raw):
    d=raw[raw.facility_id.isin(raw.facility_id.unique()[:2])].groupby('facility_id').head(150)
    bundle,report=train_compare(d)
    return d,bundle,report

def test_training_selection(trained):
    _,b,r=trained
    assert r['selected']==min(r['validation'],key=lambda n:r['validation'][n]['mae'])==b['name']
    assert set(r['test'])=={'last_value','seasonal_24h','random_forest','gradient_boosting'}
    assert len(r['test_by_facility'])==2
    assert all(0<=m['mae']<=m['rmse']<=1 for m in r['test'].values())

def test_forecast_latest(trained):
    d,b,_=trained
    now=pd.to_datetime(d.observed_at,utc=True).max()
    f=forecast_latest(d,b,now)
    assert len(f)==2 and all(0<=p['occupancy_rate']<=1 and p['horizon_minutes']==60 for p in f)
    assert all(pd.Timestamp(p['target_at'])==now+HOUR for p in f)
    assert forecast_latest(d,b,now+HOUR)==[]
    assert forecast_latest(d,b,now+pd.Timedelta(minutes=42))==[]
    with pytest.raises(ValueError): forecast_latest(d,b,pd.Timestamp(b['trained_target_through'])-HOUR)

def test_baselines(raw):
    rows=feature_rows(raw.iloc[:80]);
    assert np.array_equal(predict_rate('last_value',None,rows),rows.rate.to_numpy())
    assert np.array_equal(predict_rate('seasonal_24h',None,rows),rows.lag23.to_numpy())
