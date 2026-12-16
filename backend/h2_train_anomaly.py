"""Train and evaluate H2 anomaly detector; write local artifacts outside repo."""
import argparse, hashlib, json
from pathlib import Path
import joblib, numpy, pandas as pd, sklearn
from backend.agents.h2_anomaly import train_anomaly, detect_latest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--history',type=Path,default=Path('datasets/hospital_history.csv'))
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    root=Path(__file__).resolve().parents[1]; out=args.output.resolve()
    if out.is_relative_to(root): p.error('Choose an output directory outside the repository')
    if out.exists() and (not out.is_dir() or any(out.iterdir())): p.error('Choose a new or empty output directory')
    raw=pd.read_csv(args.history)
    bundle,report=train_anomaly(raw)
    report['history_sha256']=hashlib.sha256(args.history.read_bytes()).hexdigest()
    report['versions']={'sklearn':sklearn.__version__,'numpy':numpy.__version__,'pandas':pd.__version__,'joblib':joblib.__version__}
    issue=pd.to_datetime(raw.observed_at,utc=True,format='mixed').max()
    report['latest_historical_detection']=detect_latest(raw,bundle,issue)
    out.mkdir(parents=True,exist_ok=True)
    joblib.dump(bundle,out/'h2_anomaly.joblib',compress=3)
    (out/'metrics.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(f"History: {report['raw_rows']} rows | Facilities: {report['facilities']}")
    print('Partitions:',{k:v['rows'] for k,v in report['partitions'].items()})
    print('Threshold:',f"{bundle['threshold']:.6f}", '(validation quantile 99%)')
    for name,m in [('validation_unmodified',report['validation_unmodified']),('test_unmodified',report['test_unmodified']),*report['injected_test'].items()]:
        rate='N/A' if m['flag_rate'] is None else f"{m['flag_rate']:.2%}"
        print(f"{name:24s} {m['flagged']:5d}/{m['rows']:<5d} flagged ({rate})")
    print('Unmodified history is unlabeled; flag rate is not false-positive rate.')
    print('Saved locally:',out)

if __name__=='__main__': main()
