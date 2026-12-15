"""Offline one-hour occupancy forecast for synthetic hospital history.
Forecasts are planning signals, never evidence of present capacity.
All times are UTC; a row is assumed available at its observed_at timestamp.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor, HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

HOUR = pd.Timedelta(hours=1)
COUNTS = ['total_beds', 'occupied_start', 'admissions', 'discharges', 'occupied_end', 'available_beds']
FEATURES = ['total_beds', 'rate', 'admission_rate', 'discharge_rate', 'lag1', 'lag3', 'lag6', 'lag23', 'mean6', 'mean24', 'trend3', 'hour_sin', 'hour_cos', 'day_sin', 'day_cos']

def validate_history(raw: pd.DataFrame) -> pd.DataFrame:
    required = ['facility_id','observed_at','occupancy_rate',*COUNTS]
    if not set(required) <= set(raw.columns) or raw.empty:
        raise ValueError('Missing history columns or empty history')
    d = raw[required].copy()
    if d.isna().any().any() or d.facility_id.astype(str).str.strip().eq('').any():
        raise ValueError('Missing history values')
    # Reject naive timestamps instead of silently assuming a timezone.
    if any(pd.Timestamp(t).tzinfo is None for t in d.observed_at):
        raise ValueError('Timezone required')
    d['observed_at'] = pd.to_datetime(d.observed_at, utc=True, format='mixed')
    if d.duplicated(['facility_id','observed_at']).any():
        raise ValueError('Duplicate facility timestamp')
    for col in [*COUNTS,'occupancy_rate']:
        d[col] = pd.to_numeric(d[col], errors='raise')
    n=d[COUNTS].to_numpy(dtype=float)
    if not np.isfinite(n).all() or (n<0).any() or (n!=np.floor(n)).any() or (d.total_beds<=0).any():
        raise ValueError('Invalid counts')
    if ((d.occupied_start>d.total_beds)|(d.occupied_end>d.total_beds)|(d.available_beds!=d.total_beds-d.occupied_end)|(d.occupied_end!=d.occupied_start+d.admissions-d.discharges)).any():
        raise ValueError('Inconsistent bed accounting')
    rate=d.occupied_end/d.total_beds
    if not np.isfinite(d.occupancy_rate).all() or not np.allclose(d.occupancy_rate,rate,rtol=0,atol=1e-6):
        raise ValueError('Inconsistent occupancy rate')
    d['rate']=rate
    return d.sort_values(['facility_id','observed_at']).reset_index(drop=True)

def feature_rows(raw: pd.DataFrame) -> pd.DataFrame:
    d=validate_history(raw)
    # Split at gaps so lags and rolling windows never bridge missing hours.
    d['segment']=d.groupby('facility_id').observed_at.transform(lambda x: x.diff().ne(HOUR).cumsum())
    g=d.groupby(['facility_id','segment'],sort=False)
    for lag in (1,3,6,23):
        d[f'lag{lag}']=g.rate.shift(lag)
    for win in (6,24):
        d[f'mean{win}']=g.rate.transform(lambda x: x.rolling(win,min_periods=win).mean())
    d['trend3']=d.rate-d.lag3
    d['admission_rate']=d.admissions/d.total_beds
    d['discharge_rate']=d.discharges/d.total_beds
    next_time=d.observed_at+HOUR
    for name,value,period in [('hour',next_time.dt.hour,24),('day',next_time.dt.dayofweek,7)]:
        d[f'{name}_sin']=np.sin(2*np.pi*value/period)
        d[f'{name}_cos']=np.cos(2*np.pi*value/period)
    d['target']=g.rate.shift(-1)
    d['target_at']=next_time
    return d.dropna(subset=FEATURES).reset_index(drop=True)

def chronological_split(rows):
    labeled=rows.dropna(subset=['target']).copy()
    times=pd.DatetimeIndex(labeled.target_at.unique()).sort_values()
    if len(times)<15:
        raise ValueError('Insufficient labeled hours for temporal evaluation')
    a,b=times[int(.6*len(times))],times[int(.8*len(times))]
    # Omit boundary samples whose forecast origin predates the partition.
    train=labeled[labeled.target_at<a]
    valid=labeled[(labeled.observed_at>=a)&(labeled.target_at<b)]
    test=labeled[labeled.observed_at>=b]
    if any(x.empty for x in (train,valid,test)):
        raise ValueError('Empty temporal partition')
    return train,valid,test

def predict_rate(model_name, model, rows):
    if model_name=='last_value':
        result=rows.rate.to_numpy()
    elif model_name=='seasonal_24h':
        result=rows.lag23.to_numpy() # target t+1, seasonal origin t-23
    else:
        result=model.predict(rows[FEATURES])
    if not np.isfinite(result).all():
        raise ValueError('Non-finite prediction')
    return np.clip(result,0,1)

def metrics(y,p):
    return {'mae':float(mean_absolute_error(y,p)), 'rmse':float(np.sqrt(mean_squared_error(y,p)))}

def train_compare(raw):
    rows=feature_rows(raw)
    train,valid,test=chronological_split(rows)
    models={'last_value':None,'seasonal_24h':None,
            'random_forest':RandomForestRegressor(n_estimators=80,max_depth=12,min_samples_leaf=5,random_state=42,n_jobs=2),
            'gradient_boosting':HistGradientBoostingRegressor(max_iter=100,max_leaf_nodes=15,learning_rate=.08,early_stopping=False,random_state=42)}
    for model in models.values():
        if model is not None:
            model.fit(train[FEATURES],train.target)
    scores={name:metrics(valid.target,predict_rate(name,model,valid)) for name,model in models.items()}
    # Stable tie-break favors simple baseline; the final test never selects a model.
    selected=min(models,key=lambda name:scores[name]['mae'])
    predictions={name:predict_rate(name,model,test) for name,model in models.items()}
    test_scores={name:metrics(test.target,p) for name,p in predictions.items()}
    by_facility={}
    for fid, group in test.groupby('facility_id'):
        mask=test.facility_id.eq(fid).to_numpy()
        by_facility[str(fid)]={name:metrics(group.target,p[mask]) for name,p in predictions.items()}
    report={'synthetic_only':True,'horizon_minutes':60,'features':FEATURES,'selection_metric':'validation_mae','selected':selected,
            'partitions':{name:{'rows':len(d),'origin_from':d.observed_at.min().isoformat(),'target_to':d.target_at.max().isoformat()} for name,d in [('train',train),('validation',valid),('test',test)]},
            'validation':scores,'test':test_scores,'test_by_facility':by_facility,'raw_rows':len(raw),'facilities':int(raw.facility_id.nunique())}
    # Keep fitted model from training only, matching the evaluated model exactly.
    return {'name':selected,'model':models[selected],'features':FEATURES.copy(),'trained_target_through':train.target_at.max().isoformat(),'facility_ids':sorted(train.facility_id.unique().tolist())},report

def forecast_latest(raw,bundle,as_of):
    """Forecast only a known facility with an observation at the exact issue hour.
    Never fabricate a current observation, and never backcast before training.
    """
    now=pd.Timestamp(as_of)
    if now.tzinfo is None: raise ValueError('Timezone required')
    now=now.tz_convert('UTC')
    if now < pd.Timestamp(bundle['trained_target_through']):
        raise ValueError('Forecast precedes training cutoff')
    mask=pd.to_datetime(raw.observed_at,utc=True,format='mixed')<=now
    rows=feature_rows(raw.loc[mask])
    latest=rows[(rows.observed_at==now)&rows.facility_id.isin(bundle['facility_ids'])].copy()
    if latest.empty: return []
    preds=predict_rate(bundle['name'],bundle['model'],latest)
    return [{'facility_id':str(fid),'predicted_at':now.isoformat(),'target_at':(now+HOUR).isoformat(),'horizon_minutes':60,'occupancy_rate':float(p),'model_ref':bundle['name']} for fid,p in zip(latest.facility_id,preds)]
