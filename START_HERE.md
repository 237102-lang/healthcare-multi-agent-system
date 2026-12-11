# MedCity AI — Task 1 foundation (API-connected UI + Hub foundation)

Merged the latest API-connected project with the Hub foundation update. Datasets, contracts, frontend design and lockfile are preserved; backend/main.py includes the new Hub router. The frontend reads all 11 data/status endpoints through the Vite development proxy; H3/H4/H5 example outputs remain local examples, and partner data remains simulated.

## Existing working installation (recommended)
Stop the backend and Vite. Back up your local project, then copy the contents of this archive's `healthcare_data` into your existing working `healthcare_data`, merging folders and replacing matching files only if you have not edited them locally. Keep your local `.venv`, `frontend/node_modules` and `backend/.env`. If you have local main.py changes, merge the router import and include_router lines as documented in HUB_UPDATE_README.md instead of overwriting. No database reload or dependency reinstall is needed if the previous requirements are installed. Restart FastAPI on port 8000 and Vite in `frontend`:

```powershell
npm run dev -- --port 5177
```

Open the exact URL printed by Vite. Click the refresh icon. `API + DB connected` means all read requests succeeded and their collections passed basic checks. On failure the whole UI uses explicitly labeled local fixtures, avoiding mixed sources. All clinical/operational records are synthetic. History chart times are UTC.

## Fresh extraction
Open `healthcare_data` in VS Code. Run in a terminal from that directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt -r requirements-contracts.txt
```

Copy your existing working local `backend/.env` from your previous project privately. If you do not have one, create it from `backend/.env.example` and set local PostgreSQL credentials. Never overwrite a working config with the example. Do not recreate or reload an existing database. Start the backend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
```

In a separate terminal from `healthcare_data`:

```powershell
cd frontend; npm ci; if ($LASTEXITCODE -eq 0) { npm run dev -- --port 5177 }
```

## Verification
`http://127.0.0.1:8000/docs` shows the 12 existing GET endpoints (including `/`) plus GET `/hub/status`, POST `/hub/validate`, and POST `/hub/replay`. Replay is fixture-only; expected 13 messages and three completed task chains. `http://localhost:5177/api/health` checks the Vite proxy. In frontend run `npm run build`; in project root run `.\.venv\Scripts\python.exe -m pytest -q`. All DB data is synthetic; no live Hub or agent execution is claimed.

## Remaining Task 1 work
Initial H1–H5 implementations and tests, initial LangGraph workflow, durable Hub message/task storage and cursor, retries, activity, official health alignment, and actual partner tests with management-approved credentials, end-to-end verification, GitHub push and collaborator invitations. The user already created the private repository; no push is performed by this archive.

Never commit `.env`, `.venv`, `node_modules`, `dist` or credentials. See CONTRACTS_README.md and TEAM_SETUP.md.
