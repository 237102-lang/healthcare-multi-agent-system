# Healthcare — shared developer contracts 1.0 (proposal)

Integration Pack is still **3.0**. The internal contract version is **1.0**, independent of Hub version. Team must agree before parallel implementation. This package is based on the clean starter archive; no private .env, virtual environment or credentials are included. The existing backend and SQL files are unchanged. /health currently checks the database locally; before Hub registration, change its response and error format to Shared Technical Reference §3. No agents or LangGraph execution are implemented by this addition.

## Start
Extract to a NEW directory (do not overwrite your current .env or uncommitted code). Open a terminal in `healthcare_data`. Follow TEAM_SETUP.md for initial PostgreSQL/FastAPI setup. If just checking contracts, no PostgreSQL, GPT key or Hub access is required:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-contracts.txt
.\.venv\Scripts\python.exe -m pytest -q
```
Use the existing environment if already set up. Python 3.11+ for these models. `requirements-contracts.txt` is separate from the existing backend requirements. Full ML/LLM/OR-Tools/LangGraph dependencies are intentionally not installed here.

## Shared files
- `backend/schemas/internal.py`: proposed Python/Pydantic input/output models. For exact nested field definitions, read model source and generated JSON Schemas.
- `backend/workflows/state.py`: proposed JSON-compatible LangGraph state TypedDict; no compiled graph yet.
- `contracts/examples/`: 14 internal example JSON objects; illustrative, not agent execution results.
- `contracts/*.schema.json`: 14 generated internal JSON Schemas.
- `contracts/hub_catalog_v3.json`: 16 official Healthcare contract entries, exact field strings checked against original Shared Technical Reference §6; use source PDFs for full rules.
- `contracts/hub_payloads/`: 21 JSON Schemas for event/request/completed payload shape only. Includes required nullable fields, optional fields, enums, geometry. Not an entire Hub validator; conditional envelope, task ACK/status, auth, lifecycle, freshness, and idempotency still need implementing. Official published management JSON Schemas take precedence.
- `tests/`: local schema and guard tests. Run `python -m pytest -q`. At packaging time 299 passed (34 internal, 265 external fixture payload checks). These are parametrized checks, not 299 independent end-to-end scenarios. Existing generator `python validate_data.py` separately checks fixture integrity.

## Team ownership
| Member | Functions to implement (names proposed) | Input → output | State |
|---|---|---|---|
| H1 | assess | Incident → MedicalRequirements | medical_requirements |
| H2 | monitor | HospitalInput → HospitalSnapshot | persisted snapshot, outside graph |
| H3 | filter_candidates; rank | CandidateInput → CandidateSet; RankingInput → Recommendation | candidates, recommendation |
| H4 | fetch_routes; reserve_transport | CandidateSet → RouteSet; TransportRequest → TransportResult | route_options, transport_result |
| H5 | prepare; invalidate | PreparationInput → PreparationResult; Reassessment output | preparation_result, reassessment |
| Coordinator | create plan/version, assemble inputs, refresh H2, validate, reset stale keys, assemble and test graph | shared context and versioned plan | context, incident, ranking_inputs, transport_request |

Import models: `from backend.schemas.internal import Incident, MedicalRequirements`. For graph state use `model_dump(mode='json')`, validate with `Model.model_validate(...)`. Reject extra fields and invalid types, return only owned keys. Do not change shared schema without team review. H2 uses separate worker/scheduler; never rely on an incident running to update hospitals.

## Example flow and limits
1. H1 unwraps verified event and adds independent local professional reference; never invent details. Needs_review blocks recommendation.
2. H2 transforms DB rows into resource snapshots and explicit service evidence. Set a freshness policy for resource rows (no DB valid_until yet). Service readiness is NOT inferred from `general_bed` or `operating_room` alone.
3. H3 prefilters candidates; H4 requests routes via T5; H3 ranks valid candidates using explicit demand and resource availability. Optional groups represent aggregate demand for each group, not per-person clinical instructions. Check total demand across all allocated groups and all resources; model shape validation alone does not prove a feasible allocation. The score in sample is illustrative, not actual solver output.
4. Coordinator chooses one facility/route/reservation per plan/version for the first MVP, with explicit transport demand. Multi-leg proposals require agreed lifecycle with partners; don't add arrays to official singular payload fields. H4 gets C4 reservation via completed result. Transport capacity is not present in R11 result; `capacity_patients` and `capacity_source_ref` are local evidence only. In mock sample two-person capacity is explicitly fabricated for simulation; no real vehicle claim. Unknown capacity => hold.
5. H5 checks fresh service and resource evidence, plan version, reception, count, human approval and route/expiry. Existing hospital replies have no confirmed count/plan version: the sample adds a synthetic confirmation, not a fact inferred from `confirmed=true`. `approval_gate` illustrates deterministic checks; does not authorize real actions or replace fresh reservation/route reconciliation and C4 validation. Recheck on dispatch, reconcile already dispatched resource. Handover after simulated arrival. For R12, separate hospital-operations and Waste operator approvals, dedicated capacity; use exact external catalog and mock service fixtures.
6. Use fixed `context.test_clock` as scenario reference and current `now` for freshness; update now as simulation advances. Fixture IDs/coordinates are local; Management/GIS mapping required. Examples overlap with existing fixture traces, not a single simultaneous replay.

## Regenerate only when schemas intentionally change
From root: `python -m contracts.build_examples` and `python -m contracts.build_hub_schemas`, then `python -m pytest -q`. Changes to examples and schemas belong in same reviewed PR. Reconcile all internal/external mappings in adapters, not by changing v3.0 names. Keep .env private. The current SQL has six baseline tables only and read-only app role: future scoped write migrations are needed for snapshots, assessments, plans, approvals, activity, task outcomes and deduplication. No partner or DB acceptance was run for this update.

بالعربي: كل عضو يلتزم بنموذج المدخلات والمخرجات الخاص بوكيله، ويختبره باستخدام الأمثلة المشتركة قبل الدمج. لا تغيروا أسماء الحقول أو أنواعها من طرف واحد. هذا الأساس جاهز للمراجعة والتطوير وليس نظاماً مكتمل التنفيذ. نحتاج اعتماد الفريق للعقود الداخلية واتفاق الإدارة والفرق على المعرفات والواجهات الفعلية قبل اختبار الربط.
