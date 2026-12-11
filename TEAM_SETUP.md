# Team starter / تشغيل النسخة المشتركة

This archive includes synthetic fixtures, SQL setup and the initial FastAPI backend, not implemented agents. The local virtual environment and private .env are excluded. Each member creates their own database and credentials. The existing requirements.txt is for the data generator only; requirements-backend.txt is for FastAPI.

## Windows PowerShell (from healthcare_data)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt
Copy-Item backend/.env.example backend/.env
```

Install PostgreSQL first; use psql (add its bin directory to PATH if needed). For a NEW database only, connect as the local administrator and run:

```sql
CREATE DATABASE healthcare_db;
\c healthcare_db
\set ON_ERROR_STOP on
\i schema.sql
\i load_data.sql
CREATE USER healthcare_app;
\password healthcare_app
GRANT CONNECT ON DATABASE healthcare_db TO healthcare_app;
GRANT USAGE ON SCHEMA public TO healthcare_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO healthcare_app;
\q
```

Run psql from healthcare_data so relative paths work. If the database or role already exists, do not recreate or reimport blindly. Set the local password in backend/.env (never commit or share it). The app role is read-only for this baseline.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```

Open http://127.0.0.1:8000/health and /hospitals (expected count: 10), or /docs. See README.md for fixture use and simulation clock. The original validation report covers local data checks only. This sharing package has not been tested on another computer.

كل عضو ينشئ بيئته وقاعدة بياناته وكلمة مروره محليًا. البيانات تجريبية والـ Agents والتكامل مع الفرق الأخرى لم تكتمل بعد. لا ترفع ملف .env إلى GitHub.

## New: internal contracts v1.0
Read `CONTRACTS_README.md` before agent development. Install `requirements-contracts.txt` into your local environment and run `python -m pytest -q` from `healthcare_data`. These tests do not require a database connection. The initial `/health` format is local-only; adapt to Hub §3 before partner tests. Use the new Rev 3.1 guide with this package.
