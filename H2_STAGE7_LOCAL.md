# H2 Stage 7 — adaptive monitoring and local alert intents

Requires stages 1–6. No additional dependencies. Run with the H2 ML environment.

```powershell
& $ml -m pytest tests/test_h2_risk.py tests/test_h2_adaptive.py -q
& $ml -m backend.h2_adaptive_local --clock 2026-12-05T10:42:00+02:00 --issue 2026-12-05T08:00:00+00:00 --forecast-dir "$HOME\Downloads\MedCity_H2_Forecast_Run1" --anomaly-dir "$HOME\Downloads\MedCity_H2_Anomaly_Run1" --demo-services
```

Default intervals (engineering demo policy, not clinical standards): low 300s;
indeterminate/elevated 120s; high 60s; critical 30s. Earlier evidence/ML
expiry shortens the due time. A valid energy message triggers immediate
reassessment; repeated unchanged messages do not emit duplicate intents or
postpone the existing due time. Risk-only changes can generate notification
intents without changing the confirmed snapshot version. Snapshot changes
increment local versions. Negative facility-source readiness gates survive
energy updates. Confirmed capacity and service evidence are not fabricated.

The demonstration uses the first R08 fixture, followed by the same message,
then advances the clock by 60 seconds and finally to the resource expiry.
The CLI deliberately jumps time; it does not replay every intermediate tick.

Scope: single-threaded deterministic replay with in-memory state and fixed
initial CSV evidence. A caller must invoke poll at due times; no APScheduler
or autonomous wall-clock service is running. No automatic source reload or ML
refresh, durable alert deduplication, persistent snapshot writes, or actual
H3/H5 message delivery. Notification targets are local intents (delivered=false).
Only load joblib files created by your own trusted local training run.
No change to existing agent files, shared contracts, source tables or GitHub.
