# H3 — Hospital Recommendation (initial implementation)

Academic synthetic-data prototype; no clinical decisions, Hub requests, reservations or dispatch. Uses the existing internal v1.0 Pydantic models without changes.

## Inputs and outputs
- `select_candidates(CandidateInput) -> CandidateSet`: H1 structured requirements, H2 snapshots, explicit group demands and simulated evaluation clock; returns eligible facilities and exclusions for H4.
- `rank_hospitals(RankingInput) -> Recommendation`: revalidates candidate snapshots and fresh capacity, accepts matching current H4 routes only, ranks and proposes a single-facility allocation or hold. H4/H5 and the coordinator remain responsible for planning, approval and handover.

## Baseline decisions (proposed, subject to team review)
- One facility must satisfy all groups together. Sum explicit resource demands across groups; no inferred per-patient demand. Missing groups or empty demand means hold. Multi-facility planning and OR-Tools are deferred.
- Require readiness, fresh power, services and demanded resources; conservative power rule requires explicit sufficient kW, known supply or confirmed backup for limited/unavailable supply. Confirm this policy with H2 owner.
- Rank only candidates with unchanged snapshot version/location, current road version and unexpired route, unique route ID, and exact matching start/end points (synthetic contract assumption; agree tolerance/geometry rules with H4 for real GIS). A route failure for a facility blocks that facility.
- Proposed weights: 70% ETA, 30% remaining capacity. V0.7 ETA uses fixed-reference normalization `1 / (1 + ETA_seconds / 600)`; remaining capacity uses minimum `(available - demand) / total` over demanded resource types. Scores are policy preferences, not clinical probabilities. Tie breaks: lower ETA, facility ID, route ID. Weights and normalization are not clinically validated or official Hub requirements.
- Recheck fresh evidence at the supplied `now`, not real wall-clock time. Output `hold` without allocating if no eligible facility exists. No live database reads or side effects in H3; inputs come from the coordinator.

## Run tests (Windows PowerShell, from repository root)
```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_h3_recommendation.py
.\.venv\Scripts\python.exe -m pytest -q
```

## Run an independent demonstration using the existing example input
```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from backend.schemas.internal import RankingInput; from backend.agents.h3_recommendation import rank_hospitals; print(rank_hospitals(RankingInput.model_validate_json(Path('contracts/examples/h3_ranking_input.json').read_text(encoding='utf-8'))).model_dump_json(indent=2))"
```

Expected: proposed, `FAC-DEMO-01`, two assigned patients, 300s ETA, score 0.75, zero unassigned. This is computed from fixture inputs, not copied from the illustrative `h3_output.json` (which has an illustrative score of 1.0).

## Verification
33 H3 tests passed; full existing + H3 suite: 343 passed, 1 skipped because LangGraph is not installed in the verification environment. H3 callbacks were tested through the scaffold's `make_node`; the full compiled multi-agent graph, UI execution, actual partner services and live integration were not tested. No extra package required beyond current project dependencies.

## Integration handoff
Use `Binding(build_input, select_candidates)` and `Binding(build_input, rank_hospitals)` in the coordinator after review; the input builders must provide current snapshots, explicit group data, route set and current road state. The graph currently has no default bindings. File presence is not execution. Never change shared schemas or enable real dispatch from H3. Reassess before reservations and human approval. Do not commit `.env`, local environments or credentials.

## H3 v2 — interactive laboratory and optimization

New `backend/h3_api.py` exposes `POST /h3/candidates`, `POST /h3/rank` with the existing typed contracts, and `POST /h3/demo/{scenario}` for synthetic scenario experiments. No database writes or network calls. Start the regular backend and Vite frontend; open AI Agents → H3 Hospital recommendation lab → Run H3 Agent. The lab never uses a stored output as a fallback. The six scenarios are baseline, ranking, tradeoff (fastest lacks ICU), capacity_split, road_closed (provider failure), and power_failure. Variants are explicitly synthetic modifications to the existing ranking input, not new real incidents or live H1/H2/H4 results. Scores are relative and not clinical confidence.

`backend/agents/h3_optimizer.py` implements deterministic bounded branch-and-bound assignment of whole, explicit groups to facilities. It filters group-specific needs, fresh resources, power, readiness and current valid routes. Resources are decremented jointly across all assignments. Primary objective: maximize patients assigned; secondary: minimize sum of patient count × route ETA (patient-seconds). At most 12 groups, 20 hospitals, 100,000 search nodes. A search stopped at the node budget is explicitly not proven optimal. This is an exact-search approach when the search completes, not OR-Tools, ML, or a clinical optimization objective. The split experiment is separate from `Recommendation` and does not enter H4/H5; the original workflow still requires one facility per plan. Do not send split allocations to Hub until the team agrees on the lifecycle. No priority rule is inferred from group labels. No real reservation or dispatch.

### Local start (Windows PowerShell)
Use the extracted `healthcare_data` directory as working directory. Create `.venv`, install all three backend/contracts/workflow requirements files, and use an existing local `backend/.env` (never commit). Do not rerun SQL loader on the populated database.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt -r requirements-contracts.txt -r requirements-workflow.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```
In a second terminal from the same root:
```powershell
cd frontend
npm ci
npm run dev -- --port 5180
```
For direct API check: `Invoke-RestMethod -Method Post http://127.0.0.1:8000/h3/demo/capacity_split`. Expected: single-facility `hold`, experimental assignment of 2 patients across 2 facilities. Review JSON for detailed exclusions and allocation.

### Verification and merge
Current verification: 357 passed, 1 skipped (LangGraph unavailable in packaging environment). 14 new tests including HTTP router integration, invalid scenario, bounded search, resource sharing, stale routes, deterministic results and non-greedy allocation. JSX parsed with TypeScript parser, but Vite build/browser and PostgreSQL-backed full application could not be verified here (missing cached npm dependencies and PostgreSQL driver). Run them locally. Merge only the new/changed files into the existing Git checkout; do not overwrite teammates' work or remote README with this archived base. No shared model or Hub schema changed.

## H3 v3 — Professional lab (Foundation v0.5)

- `GET /h3/status` and `/agents` distinguish the implemented standalone simulator from the disconnected multi-agent workflow. No connection to live H1/H2/H4/H5 is claimed.
- `POST /h3/custom` accepts 1–12 explicit, indivisible groups and exactly two synthetic facilities. Each group has a patient count and total bed/ICU/OR demand; each facility has editable available capacity, ETA in minutes, power confirmation and route availability. Numeric fields are strictly validated. Base service evidence and facility total capacity remain fixed. No real medical assessment is performed; the unused critical-count field is a synthetic placeholder of zero, not an inferred clinical classification. No changes to shared schemas or ranking weights.
- Results separate initial eligibility (readiness, services and capacity) from final eligibility (including route checks). Visuals show ranked scores, single vs multi-facility assigned counts, facility allocation, actual stage runtimes, and explicit exclusions. No ETA is displayed when no patient is assigned.
- `POST /h3/benchmark` computes each of the six presets five times and reports observed median/min/max times, nodes and allocation counts. Measurements are in-process Python time, including validation during ranking, excluding HTTP, DB, fixture loading and browser rendering. They depend on hardware and are not a production load test.
- Optimization remains a bounded standalone research experiment, with no split plan sent to the coordinator, Hub, or H4/H5. Objective is unchanged: maximize assigned patient count, then minimize patient-weighted ETA; not a clinical priority policy.

### Verification for v3
392 passed, 1 skipped in the packaging environment (LangGraph unavailable). The 35 additional tests cover custom input validation, split/partial/hold decisions, initial/final eligibility, timing, benchmark and comparison with independent exhaustive search across 12 seeded small cases. JSX syntax checked with TypeScript; Vite build not verified because dependencies are not cached in the packaging environment. Use `npm ci` and `npm run build` locally. No browser or PostgreSQL integration test performed for v3 in the packaging environment. Preserve the existing local `.env` and database; don't rerun the SQL loader. Merge only the changed files and the new test into the original Git checkout after pulling teammates' updates.

Changed files from H3 Advanced: `backend/h3_api.py`, `backend/main.py`, `frontend/src/App.jsx`, `frontend/src/style.css`, `H3_IMPLEMENTATION.md`; added `tests/test_h3_professional.py`.
