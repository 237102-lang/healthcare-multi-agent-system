# H2 V2 — Stage 1: outbound partner contract previews

Independent extension of the local H2 implementation. No shared files are replaced.

## Scope

- R08 `healthcare.critical_load.summary`: H2 -> E1, one message per facility. Critical **demand** is not available supply. Uses explicitly dated official synthetic load evidence from `mock_integrations/critical_load_summaries.json`, checked against the facility's current directory load. Missing, contradictory, future or expired load evidence suppresses that message; an incoming energy reading does not renew load evidence.
- R10 `healthcare.capacity.summary`: H2 -> ED1, observed **general-bed counts** by facility group, not admission eligibility. Uses a complete roster from the hospital directory and fresh general-bed evidence for every member. No incomplete group totals; zero is valid only when explicitly observed. The sample window starts at the earliest included observation and ends at the report clock; a point sample may have equal endpoints. The dataset ID/source reference fingerprint identifies contributing observations; no patient, individual facility or forecast detail is included in the R10 payload.
- Both build fresh synthetic v3 envelopes using official catalog IDs, checked by the existing `validate_message` function. Each preview batch has a correlation UUID; each message has a new UUID. ReplayLedger can reject repeated delivery of the same message ID, but repeat previews are not durable deduplication. The later outbox/service stage must implement durable deduplication, freshness rechecks, retries and persistence before any transport.
- No Hub calls, no DB writes, no actual external sending. PostgreSQL reader uses one repeatable-read transaction for the source tables. CSV inputs are local static fixtures. Source evidence timestamps are preserved, not refreshed. Critical load fixture is historical synthetic evidence, not a live source.

## Run (PowerShell from repository root)

```powershell
$ml = "$HOME\Downloads\MedCity_H2_ML_env\Scripts\python.exe"
& $ml -m pytest tests/test_h2_partner_events.py -q
& $ml -m backend.h2_partner_local --source csv --clock 2026-12-05T10:42:00+02:00 --demo-services
& $ml -m backend.h2_partner_local --source db --clock 2026-12-05T10:42:00+02:00 --demo-services
& $ml -m backend.h2_partner_local --source csv --clock 2026-12-05T10:52:00+02:00 --demo-services
```

Initial fixture: 10 R08 messages, total critical demand 525 kW, 1 R10 observed summary with 388 general beds. At expiry: 0 R08, 0 R10, 11 suppressions. An optional `--output <new-file.json>` writes the local preview only, refusing to overwrite an existing file. Do not export inside the tracked repository if unnecessary.

## Verification

22 targeted tests passed in the reconstructed local reference tree (5.11 s); 84 tests passed when combined with the monitoring, energy and source/store suites (5.54 s). Tests include contract validation, exact totals, expiry, missing/duplicate facilities, missing/future/stale bed evidence, load conflicts, outage semantics, observed zero capacity, deterministic dataset fingerprints and SQLite/CSV parity. The user's actual PostgreSQL source and complete 669-test baseline plus these new tests need re-verification on her machine. The fixture is not a live partner integration. No code from the teammate's H2 archive was used.
