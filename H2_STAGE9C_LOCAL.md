# H2 Stage 9C — synthetic stress and regression verification

Adds only `backend/h2_stress_local.py`, `tests/test_h2_stress_local.py`, and this note. No changes to shared agents, database, UI, or trained models.

Run from the repository root using the H2 ML Python environment:

```
python -m pytest tests/test_h2_stress_local.py tests/test_h2_scheduler_local.py -q
python -m backend.h2_stress_local --sizes 10 100 500
```

The benchmark duplicates the 10 academic fixtures with unique facility IDs. It injects synthetic advisory scores, not actual model inference, and applies one real fixture R08 event to FAC-DEMO-01. It drives ScheduledReplay with a deterministic virtual timer, not APScheduler wall time. Eleven ticks verify expiry, resource immutability, no external sending, versions and duplicate suppression. Clones of initially ready facilities can have different due times; periodic check counts need not be exactly 11 times the number of facilities. Tick timing includes copying and polling the replay, not model inference, network or DB latency. The p95 is nearest-rank over 11 samples, so it equals max and is not a statistically robust tail-latency estimate. No universal SLA is asserted.

Verified in authoring environment: 6 targeted tests passed; benchmark 10 and 100 completed; 500 not verified before execution limit. Run on target Windows machine to record actual metrics. The actual APScheduler tests must run where APScheduler is installed. For full regression, run `python -m pytest -q` after all project dependencies are installed; do not infer a pass from filtered runs. The authoring copy is an archived baseline, not a checked-out copy of your exact current branch.
