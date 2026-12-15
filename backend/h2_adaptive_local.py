"""Local virtual-clock demonstration; no network, database writes or waiting."""
import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
from backend.agents.h2_sources import from_csv, demo_services
from backend.agents.h2_forecasting import forecast_latest
from backend.agents.h2_anomaly import detect_latest
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.h2_risk_local import load_local_bundle


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--clock',required=True)
    p.add_argument('--issue',required=True)
    p.add_argument('--forecast-dir',required=True,type=Path)
    p.add_argument('--anomaly-dir',required=True,type=Path)
    p.add_argument('--demo-services',action='store_true')
    args = p.parse_args()
    now = datetime.fromisoformat(args.clock)
    issue = pd.Timestamp(args.issue)
    if now.utcoffset() is None or issue.tzinfo is None or issue > pd.Timestamp(now):
        raise ValueError('Invalid replay clock or issue')
    snapshots = from_csv(now=now,services=demo_services() if args.demo_services else {})
    raw = pd.read_csv('datasets/hospital_history.csv')
    f = load_local_bundle(args.forecast_dir,'h2_forecast.joblib')
    a = load_local_bundle(args.anomaly_dir,'h2_anomaly.joblib')
    worker = AdaptiveMonitor(snapshots, forecasts={r['facility_id']:r for r in forecast_latest(raw,f,issue)},
                             anomalies={r['facility_id']:r for r in detect_latest(raw,a,issue)})
    def show(r):
        print(r['facility_id'],r['trigger'],r['snapshot']['readiness'],r['risk']['risk_level'],
              'v'+str(r['snapshot']['snapshot_version']), 'next='+r['next_check'], 'notify='+(','.join(r['notify']) or '-'))
    print('INITIAL'); [show(r) for r in worker.initial_reports()]
    event = json.loads(Path('mock_integrations/energy_events.json').read_text(encoding='utf-8'))[0]
    print('ENERGY EVENT'); show(worker.apply_energy(event,now))
    print('DUPLICATE EVENT'); show(worker.apply_energy(event,now))
    print('PERIODIC +60s'); reports=worker.poll(now+timedelta(seconds=60)); [show(r) for r in reports]
    print('EXPIRY +10min'); reports=worker.poll(now+timedelta(minutes=10)); [show(r) for r in reports]
    print('Local replay only | No external sending | No persistence | No wall-clock scheduling')

if __name__=='__main__': main()
