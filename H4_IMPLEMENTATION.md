# H4 — Ambulance Planning

MedCity AI | Healthcare multi-agent system | Local synthetic implementation

## Purpose

H4 implements goal-based adaptive planning for the shared healthcare application. It evaluates provider route evidence, selects eligible alternatives, evaluates optional transport evidence, validates recorded C4 reservation results, and proposes reassessment when road versions change. It is not a trained ML model, independent road-routing engine, or real dispatch system.

## Files

| File | Responsibility |
|---|---|
| `backend/agents/h4_ambulance.py` | Shared H4 callbacks, mock replay, route selection, reservation validation and coordinator bindings |
| `backend/agents/h4_intelligence.py` | Constraint-based route comparison and explanations |
| `backend/agents/h4_transport.py` | Optional fleet evidence models and transport optimization |
| `backend/agents/h4_replanning.py` | Road/fleet changes and replacement proposals |
| `backend/agents/h4_provider.py` | Injectable evidence provider and isolated fixture loading |
| `backend/h4_api.py` | Local FastAPI endpoints and benchmark |
| `frontend/src/H4Lab.jsx` | H4 simulation panel in the existing Routes page |
| `backend/main.py`, `frontend/src/App.jsx` | Minimal shared API and UI registration |
| `tests/test_h4_*.py` | H4 regression, policy, integration and API tests |

## Shared interfaces and workflow

- `fetch_routes(CandidateSet) -> RouteSet`: receive H3 candidates and return provider route evidence or failures. Supply `current_road_state_version` to apply the selection policy at H4; the one-argument compatibility path returns replay evidence for downstream H3 validation.
- `reserve_transport(TransportRequest) -> TransportResult`: receive the coordinator-selected single-facility plan and validate the recorded C4 result. Optional `fleet`, `current_road_state_version` and `now` allow additional checks. Return `planned` only with a completed reservation and explicit capacity evidence, otherwise `hold` with a reason.
- `review_road_change(plan, event, now, *, candidates=None, evidence=None)`: review validated road events, reject unrelated or future events and request reassessment for newer road versions. Compare fresh alternatives when supplied. Does not itself invalidate H5, increment a plan version, reserve again or dispatch.

Shared flow: H1 assessment → H3 candidate selection → H4 routes → H3 ranking → coordinator plan selection → H4 reservation → H5 preparation. H2 supplies independent hospital snapshots. The coordinator owns plan identity/version and stale-state cleanup.

### LangGraph handoff

The existing graph uses explicit `Binding` callbacks. Merge the following H4 bindings into the coordinator's reviewed binding dictionary before compiling the shared graph. The builder, fleet reader and current version below are supplied by the coordinator, not global variables or invented fixture data.

```python
from backend.agents.h4_ambulance import h4_bindings
from backend.workflows.graph import build_graph

bindings.update(h4_bindings(
    build_transport_request,
    current_road_state_version=road_version,
    read_fleet=read_fleet,  # optional; omit if no explicit fleet snapshot
))
workflow = build_graph(bindings)
```

The builder must return a valid `TransportRequest` for the current context and selected plan. If provided, the fleet reader returns a matching `FleetSnapshot`; a missing snapshot from that reader causes a hold. Bindings capture the road version for one synthetic run; rebuild after a road change. H3 ranking must use the same current version. No shared schema, graph scaffold, state definition or database migration was changed by H4.

## Decision policy

**Route selection:** check context, known facility, exact synthetic endpoints, unique route ID, provider failure, current road version and expiry. For each facility, maximize the weighted ETA (70%) and remaining evidence validity (30%) score; use ETA and route ID as deterministic tie-breaks. H3, not H4, ranks hospitals. The fixture replay currently reads the last matching route task per candidate; arbitrary multiple route alternatives can be evaluated through the explicit comparison API.

**Transport optimization:** require available vehicle, known sufficient capacity, known pickup ETA, unique vehicle ID, fresh evidence and matching plan/road version. Maximize a weighted score: total ETA (60%), capacity fit (25%), and remaining fleet evidence validity (15%); break ties with total ETA, spare capacity and resource ID. This is an advisory preference: C4 owns the actual resource assignment. If explicit fleet evidence is supplied, reject a confirmed resource that is not eligible or has inconsistent capacity. Do not infer missing capacity or pickup times from the fleet register. Plan expiry is bounded by route, reservation, and explicit capacity evidence expiry and, when supplied, confirmed fleet evidence expiry.

**Reassessment:** a newer effective road version in the same context triggers conservative reassessment, with a `Reassessment` proposal targeting H3/H4 and the old plan marked unusable in the review report. Segment-specific impact is not inferred. The coordinator must arrange H5 invalidation, fresh evidence, reranking, new plan/version and reconfirmation. A completed reservation is never dispatch approval.

## Data and API

Uses shared synthetic fixtures in `mock_integrations/` (`transportation_routes.json`, `road_events.json`, `phase1_expected_trace.json`, `ambulance_capacity.json`, `h4_reservation_bindings.json`) and inputs in `contracts/examples/`. Reservation and route responses are replayed provider evidence, not live service responses. The fixture fleet register is not a complete capacity/ETA snapshot.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/h4/status` | Local simulation status |
| GET | `/h4/demo/{scenario}` | Run normal, stale_road or insufficient_capacity preset |
| POST | `/h4/routes/compare` | Compare caller-supplied synthetic route evidence |
| POST | `/h4/transport/compare` | Compare caller-supplied fleet evidence |
| POST | `/h4/replan/review` | Review a road event and optional fresh route evidence |
| POST | `/h4/replan/transport` | Evaluate road and vehicle change; propose a replacement request |
| POST | `/h4/custom` | Evaluate custom synthetic route and ambulance inputs |
| GET | `/h4/benchmark` | Ten executions per preset; measure time and expected outcomes |

Open `http://localhost:8000/docs` for request models. Existing frontend: Routes → H4 Ambulance planning → Run H4 Agent or Run Benchmark. No separate site or database is needed. Preset UI uses recorded route and C4 evidence; it does not run the optional fleet comparison or road-change review endpoints as a full adaptive cycle. Those are callable separately via API.

## Verification (15 December 2026, local Windows installation)

- Full Python suite: **518 passed, 1 skipped**, 3.71 s (baseline 450 passed, 1 skipped; 68 additional passing tests). These are suite totals, not independent end-to-end cases.
- Frontend production build: successful, 27 modules, 1.02 s. Non-blocking JavaScript chunk-size warning (>500 kB).
- Manual shared-site scenarios: normal → `PLANNED` (2 patients, 300 s route, mock capacity 2); stale_road → `HOLD / STALE_DATA`; insufficient_capacity → `HOLD / INSUFFICIENT_CAPACITY`.
- Benchmark from local API: 30/30 expected state/reason pairs across three repeated presets; overall mean 3.651 ms.

| Preset | Runs correct | Mean (ms) | Median (ms) | Min (ms) | Max (ms) |
|---|---:|---:|---:|---:|---:|
| normal | 10/10 | 4.120 | 4.070 | 3.513 | 5.089 |
| stale_road | 10/10 | 2.750 | 2.567 | 2.361 | 3.638 |
| insufficient_capacity | 10/10 | 4.083 | 3.903 | 3.424 | 6.000 |

The benchmark measures Python preset execution including fixture reads, not HTTP round-trip, database performance, live services, full graph latency or clinical accuracy. Repeated preset outcomes do not establish general accuracy. Times vary by hardware. The benchmark figures above are from an earlier local run.

Run from the repository root (with the shared environment configured):

```powershell
python -m pytest -q
npm --prefix frontend run build
Invoke-RestMethod http://localhost:8000/h4/status
Invoke-RestMethod http://localhost:8000/h4/benchmark | ConvertTo-Json -Depth 10
```

## Remaining work / team review

- H4 bindings are available, but the complete H1–H5 graph has not been bound or executed end to end. `/workflow/status` and `/h4/status` must not be represented as connected. The shared `/agents` registry still uses its original H4 status; coordinate any status-display updates with the team.
- Integrate the coordinator's road-change handling with H5 invalidation, H3 reranking, refreshed H2 evidence, new plan identity/version and reservation reconfirmation. Test an entire synthetic recovery cycle, including rejection and timeout.
- The default adapter is fixture replay; an injected provider interface is now available, but no live/partner adapter has been connected. Agree on partner interfaces, fresh fleet evidence and lifecycle/retry rules before further integration. No external requests, live dispatch or automatic approvals are performed.
- Custom route and fleet inputs are supported through both the API and the shared frontend. Persistent decision history, live monitoring and end-to-end replanning latency measurements are not implemented.
- Review shared entry-point changes with the team and merge only through the existing branch/PR workflow. Do not commit `.env`, credentials, virtual environments, dependencies or generated frontend build output.

## Design references

Healthcare Developer Implementation Guide, H4 implementation and acceptance (pp. 9–10); Healthcare v3 Unified Team Guide, H4 engineering section; shared `CONTRACTS_README.md` and `TASK1_HANDOFF.md`. The shared contracts and team-reviewed integration decisions take precedence over local simulation preferences.

## Custom Scenario

The shared H4 frontend accepts user-defined synthetic inputs:
- Patient count and road versions.
- Up to 30 route alternatives.
- Up to 30 ambulance alternatives.
- Availability, freshness, capacity and ETA.

The backend evaluates new inputs using the existing goal-based decision algorithms. Results are calculated, not retrieved from predefined answers.

The interface displays the selected route, proposed ambulance, total ETA and exclusion reasons.

Custom scenarios evaluate one preselected synthetic facility and return PROPOSED or HOLD, never a confirmed reservation or real dispatch.

## Review improvements (18 December 2026)

These changes address the six H4 review items. They are based on the team's merged
revision `1a4442ac7442e14a56da81610e3cb7c4c0c80f1e`. No shared schemas, graph,
other agents, or external protocol messages are changed.

1. **Reservation binding:** local sidecar binds the full original TransportRequest
   (hospital, route including geometry/version/ETA/source, patient count, care needs,
   resource demand, hospital snapshot, context and plan identity) to exact request
   and confirmation message IDs and reservation ID. Same unchanged request can be
   replayed idempotently; changes require a fresh reservation. Changed count above
   capacity returns INSUFFICIENT_CAPACITY, other material mismatches return CONFLICT.
   The provider must store equivalent immutable binding evidence for live integration;
   a sidecar is not a durable cross-service reservation database.
2. **Freshness:** reject future responses, out-of-order task timestamps, wrong
   scenario, malformed or inverted event windows, mismatched route endpoints and
   expired capacity evidence. Expired road closure cannot establish current road
   condition; request fresh version evidence. Missing route data holds safely.
3. **Multi-criteria:** hard eligibility filters before scoring.
   ETA score = 1 / (1 + ETA seconds / 600); validity score = remaining seconds / 600,
   clipped to [0,1]; capacity fit = patients / capacity. Routes use 0.70 ETA +
   0.30 validity; fleet uses 0.60 total ETA + 0.25 capacity fit + 0.15 validity.
   Score components and weights are returned; the interface shows scores.
   These are explicit heuristic defaults for a synthetic classroom simulation,
   not learned weights, road safety probabilities or clinical recommendations.
4. **Dynamic replanning:** POST /h4/replan/transport checks the existing plan against
   an updated road version and fleet snapshot scoped to that plan. Fleet availability
   must represent availability to this simulated plan. When current evidence is
   invalid, evaluate fresh route alternatives and available fleet. Return HOLD when
   no option is eligible, or an advisory replacement request with suggested next
   version. No old reservation is reused, and no new reservation is confirmed.
   H3/H5 and the coordinator must rerank/review and confirm a new version; the
   coordinator supplies fresh evidence and invokes this API when changes occur.
5. **Provider boundary:** H4Provider/MockH4Provider supplies routes, reservations,
   capacity, bindings and road events, injected through H4 functions and bindings.
   Default simulation reads local files; no network calls.
6. **Regression and scale tests:** tests/test_h4_review_fixes.py covers reservation
   mismatch, future evidence, provider errors, weighted trade-offs, replanning,
   and 10/100/1000 alternatives. Run with:
   `python -m pytest tests/test_h4_review_fixes.py -q -s`.

The existing custom lab remains a synthetic single-facility calculator. The
replacement-planning API is callable from Swagger (/docs); it is not an automatic
Hub event subscriber or a completed shared H1-H5 recovery workflow.

### Review verification

- H4: 112 passing tests, including 35 new review cases.
- Full merged repository: 853 passed, 3 warnings, 18.75 s.
- Synthetic score calculation (both routes and fleet): 10 + 10 options 0.38 ms; 100 + 100 options 2.28 ms; 1000 + 1000 options 37.30 ms in the local run.
- Frontend build: 27 modules, successful; existing non-blocking chunk-size warning.
- Tested on Linux Python 3.12 with installed compatible dependencies, not the exact Windows environment, live Hub, or real hospital/dispatch service. Rerun on the target Windows installation before push.
