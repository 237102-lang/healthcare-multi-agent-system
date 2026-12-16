# H2 Stage 9A — PostgreSQL persistence and concurrent writes

This additive package contains a local integration verification CLI and eight helper tests. It does not modify previous H2 modules, shared routes, or source tables.

From the H2 worktree, using the existing ML environment:

```powershell
& $ml -m pytest tests/test_h2_postgres_verify.py tests/test_h2_sources_store.py -q
& $ml -m backend.h2_postgres_verify --clock 2026-12-05T10:42:00+02:00
```

The second command reads synthetic data through the existing PostgreSQL configuration and creates a uniquely named `h2_verify_<hex>` schema in the configured local database. It copies facility IDs only and applies the CREATE statement from migration 002 in that schema. It creates regular logged tables, not session-local temporary tables. Four parallel writers submit identical initial batches and then identical expired batches; row locks should ensure exactly ten versions per batch. The CLI also checks reconnection, atomic rollback, stale writes, and a total of twenty persisted rows. It drops only its own schema on completion by default. If interrupted abruptly, the printed schema name may remain; do not delete other schemas. `--keep` explicitly retains its schema on successful completion; not required for verification.

Requires PostgreSQL CREATE privilege on the local database. If denied, stop; do not change roles or permissions just to run the test. There is no public migration, no external sending, and no update to original hospital tables. These are simulated records, not a production deployment. Helper and storage tests passed (20 total) in the packaging environment; the actual PostgreSQL integration must be verified on the local machine. APScheduler and ongoing source refresh are separate next steps.
