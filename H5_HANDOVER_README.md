# H5 – Preparation & Handover Agent

Module: `backend/agents/h5_handover.py`
Tests: `tests/test_h5_handover.py` (39 tests)

## Role

H5 decides whether one transport plan version (plan_id + plan_version) may move
toward dispatch. It validates evidence, applies human approval checks and manages
the lifecycle state. It performs **no external action**. It does not create or
simulate approvals, call the Hub, dispatch ambulances or record arrivals on its own.
The Coordinator and Hub Adapter own those actions and call H5's lifecycle functions
with the evidence they received.

No LLM is used. Decisions are deterministic. Reception `response_text` is never parsed.

## Public functions

| Function | Purpose |
|---|---|
| `prepare(PreparationInput) -> PreparationResult` | Evaluate evidence, return `hold`, `awaiting_approval`, `approved` or `invalidated`. |
| `evaluate(PreparationInput) -> list[Finding]` | Every failed check with a stable `check` name. Used for explanation and tests. |
| `invalidate(plan, reason_code, trigger_ref) -> Reassessment` | Build the reassessment request. Targets are always H2, H3, H4. |
| `request_dispatch(PreparationInput)` | Re-run all checks immediately before dispatch. Returns `dispatch_requested` only if approved. |
| `record_dispatch_completed(result, plan, DispatchResult, now)` | Record completed dispatch evidence. Requires `dispatch_requested`. |
| `record_handover(result, arrival: Handover, now)` | Record handover only after a completed dispatch and matching arrival evidence. |
| `needs_c4_reconciliation(result)` | True when a resource may already be moving, so it cannot simply be recalled. |
| `authorize_medical_waste(...)` | R12 check. Separate hospital-operations and Waste operator approvals, dedicated service, capacity. |
| `verify_waste_completion(message, pickup_id)` | True only for a completed, matching `waste.medical_waste.collect` task_status. |

## Decision flow

`evaluate` runs checks in this order and collects every failure:

1. **Plan and clock:** scenario clock, plan expiry, route expiry, reservation expiry, road state version.
2. **Snapshot:** facility identity, snapshot version, readiness, resource demand vs. available, service readiness, power, freshness of each evidence item.
3. **Reception** (only if it matches the plan's incident, facility, plan and version): freshness, status, confirmed count, confirmed services.
4. **Approval** (only if reception passes): presence, identity and response link, explicit `approved`, approval time window, expiry.
5. **Shared gate:** `approval_gate` from `internal.py` must agree. If not, the result is `hold` with `CONFLICT`.

`prepare` picks the state by precedence: **invalidated > hold > awaiting_approval > approved**. Ties resolve to the first finding in evaluation order, so results are deterministic. Reception and approval are included in the output only if their identity matches the plan. This keeps the shared `PreparationResult` validator satisfied and prevents mismatched evidence from being carried forward.

### Outcome mapping

| Situation | State | Reason |
|---|---|---|
| Plan, route, reservation expired; road version changed; snapshot version changed; evidence expired or missing | invalidated | STALE_DATA |
| Hospital readiness not ready; required service not ready; power unavailable with unknown backup | invalidated | SERVICE_UNAVAILABLE |
| Resource below demand | invalidated | INSUFFICIENT_CAPACITY |
| Reception rejected | invalidated | REJECTED |
| Reception partial | hold | INSUFFICIENT_CAPACITY if count is short, otherwise SERVICE_UNAVAILABLE |
| Reception uncertain | hold | SERVICE_UNAVAILABLE |
| Confirmed count below plan, or confirmed count unknown | hold | INSUFFICIENT_CAPACITY, or INVALID_INPUT if unknown |
| Required service not confirmed | hold | SERVICE_UNAVAILABLE |
| Reception missing (runtime only) | hold | INVALID_INPUT |
| Reception from another plan, facility or incident | hold | CONFLICT |
| Human approval missing | awaiting_approval | APPROVAL_REQUIRED |
| Approval for another plan version or reception | awaiting_approval | CONFLICT |
| Approval expired | awaiting_approval | STALE_DATA |
| Human explicitly declined | hold | REJECTED |
| All checks pass | approved | none |

## Lifecycle

```
approved --request_dispatch--> dispatch_requested --record_dispatch_completed--> dispatched --record_handover--> handed_over
```

- An approval is not a dispatch. An ACK or HTTP 202 is not a completed dispatch.
- `record_handover` refuses anything that is not `dispatched`, so `dispatch_requested` cannot reach `handed_over`.
- `prepare` never returns `dispatch_requested`, `dispatched` or `handed_over`. The foundation LangGraph node rejects those states, so they are produced only by the lifecycle functions.

## Assumptions and limitations

- **No shared R12 waste schema** exists in `internal.py`. `authorize_medical_waste` takes explicit keyword arguments and returns a local dataclass. The team should decide whether to add a shared model. This needs approval, because it changes a shared contract.
- **No arrival or ACK schema** exists. `Handover` is used as the arrival evidence carrier, and `DispatchResult` as dispatch evidence. The Coordinator must fill them from the completed C4 or Hub message. H5 cannot verify the origin of that evidence.
- **Reason-code mapping** is a judgment call. `uncertain` has no dedicated code and maps to `SERVICE_UNAVAILABLE`. The shared `Reason` enum was not changed.
- **Reassessment targets** are always H2, H3, H4. `invalidate` does not know which evidence failed. This matches the shared reassessment example.
- **Dispatch-time reconciliation.** `invalidate` does not know whether a resource is already moving. Callers must check `needs_c4_reconciliation` and reconcile with C4 before treating resources as recallable.
- **Missing reception** cannot pass the shared `PreparationInput` schema, which requires it. The runtime hold path is tested by bypassing validation with `model_construct`.
- **Clock:** all evaluation uses `PreparationInput.now`. Nothing reads the system clock.
- **ACK handling:** there is no shared schema for a dispatch ACK, so the ACK-without-completion rule is enforced by the state machine. An ACK cannot produce `dispatched`.

## Running the tests

From the repository root:

```bash
python -m pytest -q tests/test_h5_handover.py
python -m pytest -q
```

Dependencies: `requirements-backend.txt`, `requirements-contracts.txt`, `requirements-workflow.txt`. The full suite also reads the CI placeholder variables `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` (see `.github/workflows/ci.yml`). No database is contacted by the H5 tests.

## Test coverage map

| Spec case | Test |
|---|---|
| 1 valid input | `test_valid_input_is_approved_and_echoes_evidence` |
| 2 missing reception | `test_missing_reception_cannot_pass_schema`, `test_missing_reception_at_runtime_holds_defensively` |
| 3 partial / 4 rejected / 5 uncertain | `test_partial_reception_holds`, `test_rejected_reception_invalidates_with_rejected_reason`, `test_uncertain_reception_holds_and_is_never_confirmed` |
| 6 wrong count / 7 missing services | `test_confirmed_count_below_plan_holds_for_capacity`, `test_unconfirmed_required_service_holds` |
| 8 stale snapshot / 9 expired evidence | `test_stale_snapshot_version_invalidates`, `test_expired_hospital_evidence_invalidates` |
| 10 road change / 11 expired route / 12 expired reservation | `test_changed_road_state_invalidates`, `test_expired_route_invalidates`, `test_expired_reservation_invalidates` |
| 13 missing approval / 14 wrong version / 15 wrong reception | `test_missing_approval_awaits_approval`, `test_approval_for_wrong_plan_version_is_not_carried_forward`, `test_approval_linked_to_other_reception_is_rejected` |
| 16 successful approval | `test_successful_approval_validation_passes_all_checks` |
| 17 ACK without dispatch | `test_dispatch_request_is_not_dispatched_and_cannot_hand_over` |
| 18 dispatch without arrival | `test_completed_dispatch_without_arrival_is_not_handed_over` |
| 19 handover after arrival | `test_handover_after_verified_arrival` |
| 20 invalidation / reassessment | `test_invalidation_preserves_identity_and_targets_upstream_agents`, `test_invalidation_output_matches_shared_reassessment_example_shape` |
| 21 waste without operator approval | `test_medical_waste_without_waste_operator_approval_is_held` |

Integration with the foundation LangGraph node is covered by `test_graph_node_accepts_prepare_output_for_approved_case`, `test_graph_node_holds_when_approval_missing` and `test_graph_rejects_dispatch_states_from_foundation_workflow`.
