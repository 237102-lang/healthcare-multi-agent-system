"""Train locally; write artifacts outside the shared repository."""
import argparse, hashlib, json
from pathlib import Path
import joblib
import pandas as pd
import sklearn, numpy
from backend.agents.h2_forecasting import train_compare, forecast_latest

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--history',type=Path,default=Path('datasets/hospital_history.csv'))
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    out=args.output.resolve()
    if out.is_relative_to(root): p.error('Choose an output directory outside the repository')
    if out.exists() and any(out.iterdir()): p.error('Choose a new or empty output directory')
    raw=pd.read_csv(args.history)
    bundle,report=train_compare(raw)
    report['history_sha256']=hashlib.sha256(args.history.read_bytes()).hexdigest()
    report['versions']={'sklearn':sklearn.__version__,'numpy':numpy.__version__,'pandas':pd.__version__,'joblib':joblib.__version__}
    issue=pd.to_datetime(raw.observed_at,utc=True,format='mixed').max()
    report['latest_historical_forecasts']=forecast_latest(raw,bundle,issue)
    out.mkdir(parents=True,exist_ok=True)
    joblib.dump(bundle,out/'h2_forecast.joblib',compress=3)
    (out/'metrics.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(f"History: {report['raw_rows']} rows | Facilities: {report['facilities']}")
    print('Partitions:',{k:v['rows'] for k,v in report['partitions'].items()})
    print('MODEL                    VALIDATION MAE    TEST MAE    TEST RMSE')
    for name,v in report['validation'].items():
        t=report['test'][name]
        print(f"{name:24s} {v['mae']:14.6f} {t['mae']:11.6f} {t['rmse']:12.6f}")
    print('Selected on validation:',report['selected'])
    print('Historical forecast issue:',issue.isoformat())
    print('Saved locally:',out)
if __name__=='__main__': main()
