# H2 Stage 6 — advisory risk integration (local only)

Adds `backend/agents/h2_risk.py`, `backend/h2_risk_local.py`, and `tests/test_h2_risk.py`. No changes to other agents, database schema, existing model files, or Git remotes.

The score is a proposed academic policy, not calibrated probability: capacity 0–30, one-hour forecast 0–30, anomaly 0–20, power 0–20. Floors: unavailable 90, uncertain or missing current evidence 60, predicted occupancy >=95% 60, anomaly flag 30. Levels: critical >=80, high >=60, elevated >=30, otherwise low; an otherwise low score with absent model evidence is indeterminate. Missing signals are listed explicitly; incomplete evidence must not be read as proof of low risk. Confirmed readiness and resource evidence are unchanged; no clinical or dispatch decision is authorized by this score. The model issue time must not exceed snapshot time, and each forecast expires at its target hour; anomaly evidence expires after one hour. The two source streams are separate synthetic fixtures; historical occupancy may differ from the current resource snapshot and is not reconciled by overwriting either stream. The default demonstration assumes no live partner calls and no persistence.

Run from H2 root, with the ML environment and the project's Pydantic and SQLAlchemy dependencies installed:

    & $ml -m pytest tests/test_h2_risk.py -q
    & $ml -m backend.h2_risk_local --clock 2026-12-05T10:42:00+02:00 --issue 2026-12-05T08:00:00+00:00 --forecast-dir "$HOME\Downloads\MedCity_H2_Forecast_Run1" --anomaly-dir "$HOME\Downloads\MedCity_H2_Anomaly_Run1" --demo-services

Only load joblib artifacts produced by your own trusted training run (pickle can execute code); version metadata is checked for compatibility, not authenticity. `--demo-services` adds explicit service fixture for FAC-DEMO-01 only. Expected 10 facilities, 10 forecasts and 10 anomaly signals on the supplied historical CSV. Test run in local build environment: 21 risk unit tests passed. This is not yet a scheduler, notification delivery service, or H3/H5 workflow integration. Scores require validation before any real application.
