# MedCity AI — Task 1 handoff

This is a working foundation, not the final multi-agent system. All records are synthetic. No actual dispatch or Hub message sending is triggered by the UI.

## Update the existing working installation
Stop FastAPI and Vite, back up the project, then merge the archive's `healthcare_data` contents into the working directory. Preserve `backend/.env`, `.venv`, `frontend/node_modules` and all agent work. Do not overwrite locally edited files blindly. The changed files are `backend/main.py`, `backend/workflows/state.py`, `backend/workflows/graph.py`, `backend/agents/__init__.py`, `frontend/src/App.jsx`, `frontend/src/style.css`, `requirements-workflow.txt`, `tests/test_workflow_scaffold.py`, and documentation. No DB schema or dataset change.

From `healthcare_data`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-workflow.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
```

In a second terminal from `healthcare_data`:

```powershell
cd frontend; npm run dev -- --port 5179
```

Open the URL printed by Vite. Integration → **Run backend replay** should show 13 fixture messages and three prerecorded completed task chains. `GET /workflow/status` reports dependency availability and expected agent file presence, not whether their algorithms work. Do not confuse this with the visual step-by-step replay or a real Hub call.

## Agent handoff
The graph scaffold `backend/workflows/graph.py` takes explicit `Binding(build_input, run)` objects. It does not import or run teammates' code automatically. H2 is an independent monitoring worker, not a per-incident node. The coordinator supplies reviewed candidate input with current snapshots and group demands, ranking input with current road version, a single-facility transport request, and preparation input with current evidence and human approval. Preserve state context and plan versions. Use the exact function signatures in the developer guide. All stage callbacks must be reviewed for mock-only use before binding. No real dispatch, approval generation, or side effects are implemented here. Replanning, task persistence, retries, and actual integration are follow-up work. Missing bindings stop the graph; output models are validated. For a fresh invocation, pass only the context and incident; do not reuse stale state.

Example initial wiring after H1 is reviewed (run from project root in Python):

```python
from backend.workflows.graph import Binding, build_graph
from backend.agents.h1_intake import assess
# incident is a validated synthetic Incident model supplied by the caller
workflow = build_graph({'assess': Binding(lambda state: state['incident'], assess)})
# state = workflow.invoke({'context': incident.context.model_dump(mode='json'),
#                          'incident': incident.model_dump(mode='json')})
```

The graph then stops at select_candidates if no further binding exists. The team supplies its own modules and tests, not copies of fixture output. H1–H5 expected filenames are reported by `/workflow/status`.

## GitHub initial delivery
Existing private repository: https://github.com/Deemakoshom/healthcare-multi-agent-system

From the working `healthcare_data` directory (not the parent), after checking that it is the intended Git root and that no local repository changes would be lost:

```powershell
git --version
git init -b main
git add .
git status --short
```

Review all staged files before committing; never commit `backend/.env`, `.venv`, `node_modules`, database credentials, keys or private configuration. `.env.example` is a placeholder only. If a repository or remote already exists, inspect `git status` and `git remote -v` rather than reinitializing or overwriting it. For the new empty remote only:

```powershell
git commit -m "Task 1: healthcare system foundation"
git remote add origin https://github.com/Deemakoshom/healthcare-multi-agent-system.git
git push -u origin main
```

Authenticate through GitHub when prompted. Do not force push. Add teammates and management in repository Settings → Collaborators (or Manage access) → Add people; invitations must be accepted. Each teammate clones the shared repo, creates an agent-specific branch, commits their agent module, tests and dependency changes, pushes that branch and opens a pull request. Review shared contracts before changes; do not commit personal environment files. Share the repo URL and the honest Task 1 status with management.

## Known remaining work
Initial agent modules from the team (not supplied here), actual graph binding and workflow tests, durable Hub inbox/outbox/cursor, retry/idempotency handling, official health alignment and activity reporting, management credentials and partner testing. No GitHub push or invitations have been performed by this archive. The delivery is a foundation, not an acceptance-test claim.
