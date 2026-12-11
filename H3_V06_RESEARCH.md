# MedCity AI — H3 Intelligent Optimization V0.6

Historical handoff. See H3_V07_HANDOFF.md for the current policy and audit feature.

Academic simulation only. This update extends the tested V0.5 project; no changes to shared H1–H5 models, database schema, existing recommendation weights, or transport lifecycle. No external messages or real clinical decisions.

## Run on Windows (from healthcare_data)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt -r requirements-contracts.txt -r requirements-workflow.txt -r requirements-h3-research.txt
.\.venv\Scripts\python.exe -m pytest -q
```

`requirements-h3-research.txt` installs OR-Tools. It is optional for the existing system: the CP-SAT comparison explicitly reports dependency_unavailable if absent. No fake CP-SAT output. Install the supported package on your device and rerun tests before claiming CP-SAT validation. The two skipped tests in the packaging environment were LangGraph and CP-SAT. Do not run `schema.sql` / `load_data.sql` again if your database already exists. Copy your existing local `backend/.env` (never commit it) or set the environment using `.env.example`.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```

Separate terminal:

```powershell
cd frontend
npm ci
npm run dev -- --port 5180
```

Open http://localhost:5180 → AI Agents → scroll to Adaptive allocation research. The original lab remains available. Three new panels:

* Compare solvers: choose Greedy challenge (4 patients) or 10/50/100/500 synthetic patients (5/10/20/50 indivisible groups respectively). Greedy, bounded Branch & Bound and CP-SAT share the same evidence eligibility and capacities. The 4-patient challenge is deliberately designed so greedy takes the only ICU-capable hospital first and assigns 2/4; bounded B&B proves 4/4 feasible.
* Explore weights: stable research score `w/(1+ETA_seconds/600)+(1-w)*remaining_capacity_ratio`, 21 weight choices. Both facilities must first pass all current constraints. This is a policy sensitivity experiment, not an automatic learned policy or a modification of the shared ranking contract. Weights and reference time need team agreement before adoption.
* Replay updates: finite event-driven simulation, automatically recomputes on each of six evidence changes. Displays previous and current decision, exclusions, evidence versions and measured compute time. The returned audit history is decision memory for this run; there is no persistent DB or live subscription. HOLD is a recommendation state, not a dispatch cancellation. Real event integration, reservation invalidation and H4/H5 multi-facility workflow remain future team work.

## Optimization details

`backend/agents/h3_intelligence.py` prepares common eligibility, checks context, current route geometry/version/expiry, and uses the existing readiness/service/power/resource gates. Groups remain indivisible. Capacity is shared across all assigned groups. Explicit synthetic binary priority labels are NOT inferred from ICU status, aggregate critical_count, or real medical records. Objective order: maximize assigned patients, maximize assigned explicitly high-priority patients among equal total assignments, then minimize patient-weighted ETA seconds. This policy is a research choice; H1's current schema does not supply per-group priority and clinical use is not supported.

Greedy sorts priority first, size next and selects fastest feasible route. B&B starts with the greedy incumbent, explores branches using reversible capacities, and prunes with optimistic bounds; limit 20,000 nodes in the comparison. CP-SAT uses binary assignment variables, one facility at most per group, integer resource constraints and a lexicographic objective encoded with integer weights; limit 1 second, one worker. Only completed search or solver OPTIMAL is labeled optimal. FEASIBLE is not a proof; unavailable/unknown has no assigned result. Runtime is measured on server; excludes network and shared feasibility preparation (reported separately), includes solver setup/import. These are bounded, deterministic synthetic scale experiments, not real-world load or clinical validation. The preexisting lab's bounded solver is unchanged.

Reference for CP-SAT API/status: https://developers.google.com/optimization/cp/cp_solver/

## Verification (packaging environment)

- 414 passed, 2 skipped (LangGraph and OR-Tools unavailable in packaging environment).
- 22 additional test cases: feasibility, exhaustive small-case objective comparisons, priority, search limits, six-event replay, sensitivity, challenge, API response and invalid-scale rejection (includes one conditional CP-SAT case).
- Greedy challenge: 2/4 assigned vs B&B 4/4, exact.
- Scale 500: 460/500 assigned by both Greedy and B&B; B&B node budget reached, not proven optimal.
- Both JSX files parsed with TypeScript JSX parser; Vite build could not be run because npm package cache lacked Vite. Validate build with `npm run build` locally.

## Files added / modified

Added `backend/agents/h3_intelligence.py`, `backend/h3_research_api.py`, `frontend/src/H3Research.jsx`, `tests/test_h3_intelligence.py`, `requirements-h3-research.txt`, this handoff. Modified `backend/main.py` (router registration), `frontend/src/App.jsx` (new component/version), `frontend/src/style.css` (visuals). Merge changes selectively into your original GitHub clone on a feature branch; do not overwrite other agents or remote README. No `.env`, `.git`, `.venv` or `node_modules` is included.
