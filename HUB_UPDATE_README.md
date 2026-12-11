# MedCity AI — Hub foundation update (Task 1)
The backend/ and tests/ folders are already merged in this full project archive.
This main.py is based on MedCity_AI_Healthcare_Project_Updated.zip and only adds the router import and include_router call. If main.py has new local changes, merge those two lines instead of overwriting it.
No .env, database, frontend, or installed packages are included.
Run from healthcare_data: .\.venv\Scripts\python.exe -m pytest -q
Start backend: .\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload
Local tests: GET /hub/status, POST /hub/validate (one envelope), POST /hub/replay (fixture only).
The replay validates the 13 recorded messages, including three request/ack/completed task chains. It does not run agents or send messages.
HubClient exposes explicit registration, send and polling methods; never automatically invoked by the HTTP endpoints. Requires management-approved URL, key and enabled relationships for live tests. No durable ledger/cursor, retry scheduler, activity or incident-creation support yet; runtime freshness/approval/authorization checks are not complete. The original /health response is preserved and still needs alignment with the official Hub health contract.
Source baseline: Smart City Integration Pack 3.0, Shared Technical Reference sections 2–4, and existing team catalog/payload schemas.
Verified in local test environment: 305 pytest tests, including six new adapter tests, and data validation. No live Hub or PostgreSQL test in this environment.
