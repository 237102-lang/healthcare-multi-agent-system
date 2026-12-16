# H2 Stage 5 — Local anomaly detection

Requires H2 Stage 4 and its existing `requirements-h2-ml.txt` environment.
Adds only `backend/agents/h2_anomaly.py`, `backend/h2_train_anomaly.py`,
`tests/test_h2_anomaly.py` and this note. No shared source files replaced.

Run from the H2 worktree root (PowerShell):

    $ml = "$HOME\Downloads\MedCity_H2_ML_env\Scripts\python.exe"
    $env:OMP_NUM_THREADS = "2"
    $env:OPENBLAS_NUM_THREADS = "2"
    & $ml -m pytest tests/test_h2_forecasting.py tests/test_h2_anomaly.py -q
    & $ml -m backend.h2_train_anomaly --output "$HOME\Downloads\MedCity_H2_Anomaly_Run1"

The command trains Isolation Forest on the earliest 60% of eligible hours,
calibrates its alert threshold at the 99th percentile of scores on the next
20%, and evaluates the last 20%. Features use current and six prior contiguous
observations only. It saves a trusted local Joblib model and a JSON report
outside the repository. Do not load untrusted Joblib files.

Full synthetic CSV test in authoring environment: 21,600 rows; train 12,920,
validation 4,310, test 4,310. Threshold 0.612214; 42/4,310 unmodified test
rows flagged (0.97%). Severe isolated synthetic perturbations: 90/90 abrupt
surges, 90/90 abrupt drops, 90/90 high-turnover hours flagged. Perturbations
use approximately 30% of capacity, respect within-row accounting, and are
spaced 48 hours apart per facility. These are illustrative challenge cases,
not real incident labels; unmodified history is unlabeled, so the flag rate
is not a false-positive rate. No clinical accuracy or subtle-anomaly detection
claim is supported. Calibration target is an engineering choice, not a medical
threshold. Alerts remain advisory and never change confirmed resource counts
or readiness. No DB writes, networking, or Git publication.
