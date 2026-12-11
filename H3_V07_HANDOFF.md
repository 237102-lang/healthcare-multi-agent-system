# H3 V0.7 — Improved decision policy and local event ingress

Academic synthetic simulation. Keep V0.6 as a backup. Shared Pydantic schemas and official Hub contracts unchanged. No live Hub subscription or medical authorization, reservation, cancellation, or dispatch.

## Changes

- Main `rank_hospitals` now uses `ETA_score = 1/(1+ETA_seconds/600)` with 70% ETA and 30% bottleneck spare capacity. Unlike min-max scaling it allows genuine tradeoffs with two hospitals. Eligibility and route/version checks still precede scoring. These are proposed team policy parameters, not medically validated weights. Existing historical fixtures are contract examples rather than expected exact scores.
- Research solver comparison now lexicographically maximizes total assigned, then explicitly high-priority assigned, then minimizes high-priority patient-seconds, then all assigned patient-seconds. Priority remains explicit synthetic labels, not inferred from diagnosis or aggregate critical count. Greedy is heuristic; Branch & Bound uses optimistic bounds; CP-SAT uses sequential integer optimization stages with a shared 1-second search budget and marks optimal only if every stage is proved. A feasible incumbent is retained if search is incomplete.
- `Auto select solver` chooses Branch & Bound first for <=12 groups and <=48 feasible group/facility pairs, otherwise CP-SAT first. Greedy supplies a feasible incumbent, and the other bounded exact engine is tried if needed. These thresholds are a proposed engineering heuristic, not a measured universal optimum. The comparison button still runs all three engines. The V0.5 multi-facility lab remains the original experimental solver; priorities and automatic selection are in Adaptive allocation research, not the official H4/H5 lifecycle.
- `POST /h3/events` is an opt-in authenticated local ingress. A trusted coordinator supplies a **complete** CandidateInput, RouteSet, road_version, sequence, event_id and source label. On receipt it calculates a new single-facility recommendation, records previous/current state in PostgreSQL, and returns the decision. No automatic network listener to Hub or automatic plan cancellation. Per-correlation sequence is strict; stale clocks, road versions and stale/changed same-version hospital snapshots are rejected. Transaction locking and unique IDs support retry without duplicate records. `GET /h3/events/history/{correlation_id}` returns the last 100 records. Token is a local shared secret, not official Hub auth; don't expose the API publicly. No actual partner integration is claimed.

## First run: unchanged workflow

Reuse the V0.6 virtual environment to save space, or install the same four requirements files. Run `python -m pytest -q`. In the new directory copy existing `backend/.env` privately. Start API and frontend as before. `npm ci` then `npm run build` / `npm run dev -- --port 5180`.

## Optional durable audit: separate migration, only after normal tests

Existing database role `healthcare_app` was read-only. Do not rerun schema.sql/load_data.sql and do not grant blanket write access. Run `migrations/001_h3_decision_audit.sql` against `healthcare_db` as its authorized owner (e.g. `psql -U postgres -d healthcare_db -v ON_ERROR_STOP=1 -f migrations/001_h3_decision_audit.sql`). It creates one table and grants only SELECT and INSERT on that table to healthcare_app. If your role differs, have the DB owner review the grant. Existing hospital data is untouched. Back up before migrations.

Generate a random token locally and put it in `backend/.env` as `H3_EVENT_TOKEN=<random value with at least 32 characters>` (never share or commit it). Restart backend. Run `python -m backend.h3_event_demo` with the same Python environment. It sends two synthetic evidence events, retries the second and verifies the persisted history; every run uses a new correlation ID. The normal browser replay remains in-memory. To verify persistence across restart, use GET history with the local token and the printed correlation ID after restarting the backend. The token is never needed in the frontend. Keep only synthetic records in the audit table.

## Verification and limits

421 passed, 2 skipped in packaging environment (LangGraph and OR-Tools unavailable). Existing exhaustive small-case tests updated to verify the revised objective. Added tests for stable scoring, solver selection, transition and stale evidence rejection, and HTTP authentication (mocked persistence). Actual PostgreSQL migration/transaction/idempotency smoke, revised CP-SAT execution, full Vite build and real partner messages still require local verification. No database credentials or generated environments are included. V0.6 documentation is historical; this file supersedes its policy and feature status.
