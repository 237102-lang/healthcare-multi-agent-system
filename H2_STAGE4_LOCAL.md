# H2 Stage 4: local forecasting

Additive files only. No network requests, Git operations, database writes or changes to confirmed capacity. Dependency installation may require PyPI access; training is offline. A separate Python environment is recommended. Python 3.11 and the versions in requirements-h2-ml.txt are the target. The tests need pytest. Earlier H2 tests also need the project dependencies, so run those in the existing environment.

From the repository root on Windows, create a new local environment outside the repository and install dependencies:

    $ml = "$HOME\Downloads\MedCity_H2_ML_env\Scripts\python.exe"
    & $py -m venv "$HOME\Downloads\MedCity_H2_ML_env"
    & $ml -m pip install -r requirements-h2-ml.txt "pytest>=8,<10"
    $env:OMP_NUM_THREADS = '2'
    $env:OPENBLAS_NUM_THREADS = '2'
    & $ml -m pytest tests/test_h2_forecasting.py -q
    & $ml -m backend.h2_train --output "$HOME\Downloads\MedCity_H2_Forecast_Run1"

Output directory must be new or empty and outside the repository. The program saves metrics.json (with per-facility errors, partitions, versions, and input hash) and h2_forecast.joblib. Only load model files that you created and trust. Do not publish the output automatically.

The dataset contains hourly synthetic records. Each prediction uses the current completed observation and up to 23 prior hours, with calendar features in UTC. Target is the next observed hour, not current occupancy. Rows crossing gaps and partition boundaries are excluded. The global chronological partition is approximately 60/20/20 after lag construction. Models train on the first partition, selection uses validation MAE, and the final test is held out. The two baselines are last value and same hour previous day; the competitors are random forest and histogram gradient boosting. Predictions are clipped to [0, 1]. No refitting on test data. Report errors are fractions; multiply by 100 for percentage points. Forecast examples use the last historical issue hour, not today's date. Real-time forecast attachment is not included; historical examples do not establish current capacity or clinical accuracy. Anomaly detection and integration are separate future stages.
