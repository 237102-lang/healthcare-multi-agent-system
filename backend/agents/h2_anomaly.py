"""Offline anomaly detection for synthetic hourly hospital observations.
An alert is a request to inspect evidence, not proof of an outage or a change
in confirmed capacity. No external requests or database writes.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from backend.agents.h2_forecasting import HOUR, validate_history

FEATURES = ['rate', 'admit_rate', 'discharge_rate', 'net_rate',
            'prior6_rate', 'rate_delta6', 'admit_delta6', 'discharge_delta6']


def anomaly_rows(raw):
    d = validate_history(raw)
    d['segment'] = d.groupby('facility_id').observed_at.transform(lambda s: s.diff().ne(HOUR).cumsum())
    d['admit_rate'] = d.admissions / d.total_beds
    d['discharge_rate'] = d.discharges / d.total_beds
    d['net_rate'] = (d.occupied_end - d.occupied_start) / d.total_beds
    g = d.groupby(['facility_id', 'segment'], sort=False)
    for col, name in [('rate','prior6_rate'), ('admit_rate','prior6_admit'), ('discharge_rate','prior6_discharge')]:
        d[name] = g[col].transform(lambda s: s.shift(1).rolling(6,min_periods=6).mean())
    d['rate_delta6'] = d.rate - d.prior6_rate
    d['admit_delta6'] = d.admit_rate - d.prior6_admit
    d['discharge_delta6'] = d.discharge_rate - d.prior6_discharge
    return d.dropna(subset=FEATURES).reset_index(drop=True)


def split_rows(d):
    times = pd.DatetimeIndex(d.observed_at.unique()).sort_values()
    if len(times) < 30:
        raise ValueError('Insufficient history for anomaly calibration')
    a,b = times[int(.6*len(times))], times[int(.8*len(times))]
    return d[d.observed_at<a], d[(d.observed_at>=a)&(d.observed_at<b)], d[d.observed_at>=b]


def scores(bundle, rows):
    if rows.empty:
        return np.array([],dtype=float)
    result = -bundle['model'].score_samples(rows[FEATURES])
    if not np.isfinite(result).all():
        raise ValueError('Non-finite anomaly score')
    return result


def inject_examples(raw, test, kind):
    """Known synthetic perturbations of isolated test hours; not real labels.
    Separate injection runs for each type; six prior hours stay unmodified.
    """
    if kind not in ('surge','drop','turnover'):
        raise ValueError('Unknown injection')
    d = validate_history(raw)
    keys = set(zip(test.facility_id, test.observed_at))
    selected = []
    for fid, rows in d.groupby('facility_id',sort=False):
        last = None
        for i,r in rows.iterrows():
            if (fid,r.observed_at) not in keys or (last is not None and r.observed_at-last<pd.Timedelta(hours=48)):
                continue
            n = int(r.total_beds); start = int(r.occupied_start)
            step = max(1,int(np.ceil(.3*n)))
            if kind=='surge':
                if n-start<step: continue
                a,dis = step,0
            elif kind=='drop':
                if start<step: continue
                a,dis = 0,step
            else:
                # Simultaneous unusual admissions and discharges, no net bed change.
                if start<step or n-start<step: continue
                a=dis=step
            end=start+a-dis
            d.loc[i,['admissions','discharges','occupied_end','available_beds','occupancy_rate']]=[a,dis,end,n-end,end/n]
            selected.append((fid,r.observed_at)); last=r.observed_at
    rows=anomaly_rows(d)
    mask=pd.MultiIndex.from_frame(rows[['facility_id','observed_at']]).isin(selected)
    return rows.loc[mask].copy()


def train_anomaly(raw, quantile=.99):
    if not 0.9 <= quantile < 1:
        raise ValueError('Calibration quantile must be in [0.9, 1)')
    train,valid,test=split_rows(anomaly_rows(raw))
    if any(x.empty for x in (train,valid,test)):
        raise ValueError('Empty anomaly partition')
    model=IsolationForest(n_estimators=150,max_samples=512,random_state=42,n_jobs=2)
    model.fit(train[FEATURES])
    bundle={'model':model,'name':'isolation_forest','features':FEATURES.copy(),
            'facility_ids':sorted(train.facility_id.unique().tolist()),
            'trained_through':train.observed_at.max().isoformat(),
            'calibrated_through':valid.observed_at.max().isoformat()}
    threshold=float(np.quantile(scores(bundle,valid),quantile))
    bundle['threshold']=threshold
    def evaluate(rows):
        s=scores(bundle,rows)
        flagged=int((s>threshold).sum())
        return {'rows':len(s),'flagged':flagged,'flag_rate':flagged/len(s) if len(s) else None}
    report={'synthetic_only':True,'model':bundle['name'],'threshold':threshold,'validation_quantile':quantile,
            'features':FEATURES,'raw_rows':len(raw),'facilities':int(raw.facility_id.nunique()),
            'partitions':{name:{'rows':len(rows),'from':rows.observed_at.min().isoformat(),'through':rows.observed_at.max().isoformat()} for name,rows in [('train',train),('validation',valid),('test',test)]},
            'validation_unmodified':evaluate(valid),'test_unmodified':evaluate(test),
            'injected_test':{kind:evaluate(inject_examples(raw,test,kind)) for kind in ('surge','drop','turnover')},
            'test_by_facility':{str(fid):evaluate(rows) for fid,rows in test.groupby('facility_id')},
            'limitations':'Unmodified synthetic history is unlabeled; flag rate is not a measured false-positive rate. Injection detection rates do not establish real-world accuracy.'}
    return bundle,report


def detect_latest(raw,bundle,as_of):
    now=pd.Timestamp(as_of)
    if now.tzinfo is None:
        raise ValueError('Timezone required')
    now=now.tz_convert('UTC')
    if now<=pd.Timestamp(bundle['calibrated_through']):
        raise ValueError('Detection must follow calibration cutoff')
    # Filter before computing features; do not look at later observations.
    times=pd.to_datetime(raw.observed_at,utc=True,format='mixed')
    if not (times<=now).any(): return []
    rows=anomaly_rows(raw.loc[times<=now])
    latest=rows[(rows.observed_at==now)&rows.facility_id.isin(bundle['facility_ids'])]
    return [{'facility_id':str(fid),'observed_at':now.isoformat(),'model_ref':bundle['name'],
             'anomaly_score':float(score),'threshold':bundle['threshold'],
             'flagged':bool(score>bundle['threshold']),
             'advisory_only':True} for fid,score in zip(latest.facility_id,scores(bundle,latest))]
