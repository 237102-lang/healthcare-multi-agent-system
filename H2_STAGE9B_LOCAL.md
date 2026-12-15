# H2 Stage 9B: bounded scheduled replay

Adds an independent APScheduler 3.x entry point; no existing project files replaced.
Install `python -m pip install -r requirements-h2-scheduler.txt` in the H2 ML environment.
Run `python -m pytest tests/test_h2_scheduler_local.py -q`. Two tests exercise real APScheduler and skip when the dependency is absent; after installation all 14 should execute.

```powershell
& $ml -m backend.h2_scheduler_local --forecast-dir "$HOME\Downloads\MedCity_H2_Forecast_Run1" --anomaly-dir "$HOME\Downloads\MedCity_H2_Anomaly_Run1" --power-event
```

Default speed 60x, 11 simulated minutes, 0.25-second scheduler heartbeat. The actual timestamps of checks may differ slightly from manual replay. Per-facility adaptive deadlines and evidence expiry remain in AdaptiveMonitor. Overdue work is coalesced, not replayed for each missed interval. A monotonic clock prevents clock regression; one scheduler job instance and a lock prevent concurrent updates; copy-before-commit prevents partially applied failed polls. Exceptions and timeout stop the scheduler; Ctrl+C shuts it down. Only local, self-trained model bundles should be loaded.

This is a bounded historical simulation using fixed synthetic evidence, not a live refresh/ingestion service. No database writes, network sends, dispatch, or real H5 agent. The separate PostgreSQL verifier tests persistence/concurrency in an isolated schema; this scheduler does not persist. The independent review UI remains manual. The scheduler does not simulate newly arriving observations or refresh ML predictions; stale evidence becomes unconfirmed. No claim of clinical validity. For deployment, add a real source refresh and delivery/persistence coordination, with explicit approval and integration testing.
