from pathlib import Path
import numpy as np
import pandas as pd
import pytest
from backend.agents.h2_anomaly import (FEATURES, anomaly_rows, split_rows, inject_examples,
    train_anomaly, detect_latest, scores)
from backend.agents.h2_forecasting import HOUR

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def raw():
    return pd.read_csv(ROOT/'datasets/hospital_history.csv')

@pytest.fixture(scope='module')
def sample(raw):
    return raw.groupby('facility_id').head(180).copy()

@pytest.fixture(scope='module')
def trained(sample):
    return train_anomaly(sample)


def test_actual_history(raw):
    d=anomaly_rows(raw)
    assert len(d)==21540 and d.facility_id.nunique()==10
    assert np.isfinite(d[FEATURES]).all().all()


def test_no_future(raw):
    d=raw.iloc[:100]
    prefix=anomaly_rows(d.iloc[:61])
    full=anomaly_rows(d)
    pd.testing.assert_frame_equal(prefix[FEATURES],full.iloc[:len(prefix)][FEATURES])


def test_gap(raw):
    d=anomaly_rows(raw.iloc[:30].drop(index=15))
    assert len(d)==(15-6)+(14-6)


def test_independent_facilities(sample):
    d=anomaly_rows(sample)
    for fid,rows in sample.groupby('facility_id'):
        pd.testing.assert_frame_equal(d[d.facility_id==fid][FEATURES].reset_index(drop=True),anomaly_rows(rows)[FEATURES])


def test_prior_excludes_current(raw):
    d=anomaly_rows(raw.iloc[:20])
    assert d.iloc[0].prior6_rate==pytest.approx((raw.iloc[:6].occupied_end/raw.iloc[:6].total_beds).mean())


def test_temporal_split(sample):
    a,b,c=split_rows(anomaly_rows(sample))
    assert a.observed_at.max()<b.observed_at.min()
    assert b.observed_at.max()<c.observed_at.min()


def test_calibration(sample,trained):
    b,r=trained
    _,v,t=split_rows(anomaly_rows(sample))
    assert b['threshold']==pytest.approx(np.quantile(scores(b,v),.99))
    assert r['test_unmodified']['flagged']==int((scores(b,t)>b['threshold']).sum())
    assert b['trained_through'] < b['calibrated_through']


@pytest.mark.parametrize('kind',['surge','drop','turnover'])
def test_injections(sample,kind):
    _,_,test=split_rows(anomaly_rows(sample))
    before=sample.copy(deep=True)
    injected=inject_examples(sample,test,kind)
    assert not injected.empty
    assert (injected.occupied_end==injected.occupied_start+injected.admissions-injected.discharges).all()
    assert (injected.available_beds>=0).all()
    assert set(zip(injected.facility_id,injected.observed_at))<=set(zip(test.facility_id,test.observed_at))
    for _,group in injected.groupby('facility_id'):
        assert group.observed_at.diff().dropna().ge(pd.Timedelta(hours=48)).all()
    pd.testing.assert_frame_equal(before,sample)


def test_latest(sample,trained):
    b,_=trained
    now=pd.to_datetime(sample.observed_at,utc=True).max()
    results=detect_latest(sample,b,now)
    assert len(results)==10
    assert all(r['advisory_only'] and r['flagged']==(r['anomaly_score']>r['threshold']) for r in results)
    assert detect_latest(sample,b,now+HOUR)==[]
    with pytest.raises(ValueError): detect_latest(sample,b,b['calibrated_through'])
    with pytest.raises(ValueError): detect_latest(sample,b,'2026-12-05T12:00:00')


def test_unknown_facility(sample,trained):
    b,_=trained
    now=pd.to_datetime(sample.observed_at,utc=True).max()
    changed=sample.copy();changed['facility_id']='UNKNOWN-'+changed.facility_id
    assert detect_latest(changed,b,now)==[]


def test_invalid_history(raw):
    d=raw.iloc[:30].copy();d.loc[0,'available_beds']=999
    with pytest.raises(ValueError): anomaly_rows(d)


def test_reject_short_history(raw):
    with pytest.raises(ValueError): train_anomaly(raw.iloc[:20])


def test_reject_invalid_quantile(sample):
    with pytest.raises(ValueError): train_anomaly(sample,1.0)
