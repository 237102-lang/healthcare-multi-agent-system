"""Read-only local demonstration of H2 with its two trained ML bundles."""
import argparse
import json
from pathlib import Path
import joblib
import pandas as pd
import sklearn, numpy
from backend.agents.h2_forecasting import forecast_latest
from backend.agents.h2_anomaly import detect_latest
from backend.agents.h2_sources import from_csv, demo_services
from backend.agents.h2_risk import assess_risk


def load_local_bundle(directory, filename):
    # joblib uses pickle; only load bundles produced by your own training run.
    report = json.loads((directory/'metrics.json').read_text(encoding='utf-8'))
    current = dict(sklearn=sklearn.__version__, numpy=numpy.__version__, pandas=pd.__version__, joblib=joblib.__version__)
    if report.get('versions') != current or report.get('synthetic_only') is not True:
        raise ValueError('Incompatible model versions or missing synthetic provenance; retrain locally')
    return joblib.load(directory/filename)


def evaluate(raw, snapshots, forecast_bundle, anomaly_bundle, issue):
    issue = pd.Timestamp(issue)
    if issue.tzinfo is None:
        raise ValueError('Aware model issue time required')
    if any(issue > pd.Timestamp(s.test_clock) for s in snapshots):
        raise ValueError('Model issue time cannot follow snapshot clock')
    f = {r['facility_id']:r for r in forecast_latest(raw, forecast_bundle, issue)}
    a = {r['facility_id']:r for r in detect_latest(raw, anomaly_bundle, issue)}
    return [assess_risk(s,f.get(s.facility_id),a.get(s.facility_id)) for s in snapshots]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--clock',required=True)
    p.add_argument('--issue',required=True,help='Explicit historical observation hour')
    p.add_argument('--forecast-dir',required=True,type=Path)
    p.add_argument('--anomaly-dir',required=True,type=Path)
    p.add_argument('--demo-services',action='store_true')
    args=p.parse_args()
    snapshots=from_csv(now=args.clock,services=demo_services() if args.demo_services else {})
    raw=pd.read_csv('datasets/hospital_history.csv')
    f=load_local_bundle(args.forecast_dir,'h2_forecast.joblib')
    a=load_local_bundle(args.anomaly_dir,'h2_anomaly.joblib')
    result=evaluate(raw,snapshots,f,a,args.issue)
    for r in result:
        pred = r['forecast']['occupancy_rate'] if r['forecast'] else None
        print(f"{r['facility_id']:14s} {r['confirmed_readiness']:11s} risk={r['risk_level']:13s} score={r['score']:3d} forecast={pred:.2%}" if pred is not None else f"{r['facility_id']} {r['confirmed_readiness']} risk={r['risk_level']} score={r['score']} forecast=N/A")
        print('  reasons:', ', '.join(r['reasons']) or '-')
        print('  missing:', ', '.join(r['missing_evidence']) or '-')
    print('Facilities:',len(result),'| Forecasts:',sum(r['forecast'] is not None for r in result),'| Anomaly signals:',sum(r['anomaly'] is not None for r in result))
    print('Advisory only | No capacity updates | No external sending | No persistence')


if __name__=='__main__': main()
