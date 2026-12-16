# H2 scheduled persistence and consumer integration (local verification)

This additive stage connects the existing adaptive monitor, SnapshotStore and APScheduler driver. It reads the original synthetic hospital tables once, then uses fixed-clock replay and previously trained local models. Each successful evaluation batch is written atomically before notification intents are returned. A failed write stops the scheduled run; no attempted batch is reported as committed. The single-statement `read_current(engine, facility_ids)` reader returns latest persisted snapshots, rejects missing or inconsistent identities, and leaves freshness and eligibility checks to the consumer at its decision clock. H3's actual candidate selector and H5's shared fixture approval gate are tested against independent DB connections. The original H2 and team files are not replaced.

## Windows run (PowerShell)

From the existing H2 worktree with its ML environment and previously installed scheduler/backend requirements:

```powershell
& $ml -m pytest tests/test_h2_persisted_local.py -q
```

The actual APScheduler test is skipped if that dependency is not installed. PostgreSQL replay needs a local test database with CREATE SCHEMA permission. The test uses a newly generated isolated schema and cleans it up on completion or ordinary exception; no source table writes occur. If using the existing local test database, an administrator may temporarily grant CREATE to the application role, then revoke it immediately after the run, including on failure. Never run against a shared/production database. If forcibly terminated, inspect and clean up only the schema printed by this invocation.

```powershell
& $ml -m backend.h2_persisted_local --forecast-dir "$HOME\Downloads\MedCity_H2_Forecast_Run1" --anomaly-dir "$HOME\Downloads\MedCity_H2_Anomaly_Run1"
```

Expected: 10 initial versions; 1 new version after the synthetic power event; duplicate produces no additional version; expiry produces 10 new versions, for 21 history rows. H3 candidates change from 1 to 0 and H5 fixture gate changes from PASS to BLOCKED. The reader uses independent connections. The scheduler's number of periodic checks depends on timing. The final schema is removed.

## Scope and limits

This is a bounded, single-writer replay, not a restartable production worker. No fresh source ingestion after initialization, durable notification outbox, live Hub delivery, live H5 agent, or shared database migration is performed. ML risk signals remain advisory in memory; the persisted HospitalSnapshot carries the authoritative observed state, not a capacity inferred from ML. The existing SnapshotStore handles database versioning. H3/H5 can consume `read_current` when the coordinator installs the migration in the agreed database and connects their real workflow. The existing local R08/R10 preview remains separate; live partner acceptance belongs to Phase 2.
