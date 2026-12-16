# H2 Stage 3 — source adapters and snapshot persistence

Additive local-only files. No existing source or agent files replaced. No network sends.

From repository root, with the existing Python environment:

    python -m pytest tests/test_h2_monitoring.py tests/test_h2_energy.py tests/test_h2_sources_store.py -q
    python -m backend.h2_local --source csv --clock 2026-12-05T10:42:00+02:00 --demo-services

The demo-services option uses only the explicit FAC-DEMO-01 service evidence in contracts/examples/h2_input.json. Other hospitals remain uncertain in the absence of explicit service evidence. Resource TTL is a proposed ten-minute policy matching that fixture; source timestamps are never refreshed artificially. Without demo-services all facilities lack service evidence. Negative source facility readiness is an additional conservative gate.

For PostgreSQL read-only mode, configure local backend/.env from backend/.env.example (never commit credentials), then use --source db instead of csv. For optional writes, first apply migrations/002_h2_snapshot_history.sql to an explicitly chosen local test database containing the original schema/data. Then add --persist. Do not run schema.sql or load_data.sql against an existing populated database just for this stage. Snapshot persistence changes only the new table. A repeated unchanged check updates last_checked_at, not the version. A changed snapshot creates a new version. Notification targets are returned as metadata only.

The tests exercise the source adapters and store against an isolated SQLite database; real PostgreSQL migration, concurrent writes, and local credentials must be verified separately. PostgreSQL writes lock existing facility rows. Stage 2 replay state and event deduplication are not yet persisted or wired into the polling adapter; do not use baseline polling to replace active event state. Scheduler, ML forecasting, and live integration are later stages.
