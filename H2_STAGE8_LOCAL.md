# H2 local integration and review

This standalone loopback FastAPI/HTML lab uses the actual H2 adaptive monitor, trained local model bundles, and existing H3 candidate selection. H5 is represented only by the shared `approval_gate` with an existing simulated fixture, not an H5 agent implementation. No real approvals, dispatch, external delivery, database writes, or changes to shared frontend/main.py. No automatic wall-clock scheduler: the buttons advance a fixed replay clock. The current status is based on CSV and the explicitly enabled FAC-DEMO-01 service fixture. Nine other facilities lack service-level evidence.

From the H2 worktree, using the existing H2 ML virtual environment with backend and contract dependencies installed:

    python -m pytest tests/test_h2_review_local.py -q
    python -m backend.h2_review_local --forecast-dir PATH_TO_LOCAL_FORECAST_RUN --anomaly-dir PATH_TO_LOCAL_ANOMALY_RUN

Open http://127.0.0.1:8012. Use only joblib bundles you trained yourself, and do not expose the lab to a network. Stop with Ctrl+C. All state is in memory. The fixed synthetic incident is the existing H3 fixture. The H5 gate tests the original fixed plan and snapshot version, not a new approval. Reset reproduces the initial state. An R08 event excludes the only eligible facility from H3 and blocks the fixed H5 gate; repeated event does not duplicate notifications. Expiry removes current evidence confirmation. This is integration evidence, not a full multi-agent workflow or an operational medical system.
