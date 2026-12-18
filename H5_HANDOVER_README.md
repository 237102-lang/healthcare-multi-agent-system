# H5 – Preparation & Handover Agent

Module: `backend/agents/h5_handover.py`
Tests: `tests/test_h5_handover.py` (197 tests)

## 1. Role and boundaries

H5 decides whether one transport plan version (`plan_id` + `plan_version`) may move toward dispatch. It validates evidence, checks human approval, manages the dispatch and handover lifecycle, and produces structured reassessment requests.

H5 performs **no external action**. It does not create or simulate approvals, call the Hub, dispatch ambulances or record arrivals on its own. The Coordinator and Hub Adapter own those actions. They call H5's functions with the evidence they received.

**Technique:** deterministic, rule-based reasoning and an explicit finite state machine. **No LLM is used.** Reception `response_text` is never parsed. Every decision is traceable to explicit findings.

## 2. Architecture

```
PreparationInput ──► evaluate() ──► [Finding ...] ──► decide() ──► Decision
                    (rules)          outcome, reason,    │         result, explain(), evidence_refs
                                     check, detail       │
                                                         ▼
                                              prepare() → PreparationResult
                                                         │
              request_dispatch() ──► dispatch_requested  │
                                                         ▼
                 record_dispatch_completed() ──► dispatched   (FSM-checked, temporal rules)
                                                         ▼
                 record_handover() ──► handed_over            (FSM-checked, temporal rules)

invalidate() ──► Reassessment (adaptive targets, failed checks in)
authorize_medical_waste() / verify_waste_completion()  (R12, separate pathway)
```

Evaluation runs in this order and records **every** failure:

1. Scenario clock. If `now` precedes the scenario clock, evaluation stops with `INVALID_INPUT`.
2. Plan, route and reservation expiry, and road state version.
3. Snapshot identity (facility), snapshot version, readiness, resource demand, service readiness, power freshness.
4. Reception identity, time window, status, confirmed count and confirmed services. **Only if reception passes:**
5. Approval identity, blank reference, explicit `approved`, approval time window, expiry.
6. Shared `approval_gate` from `backend/schemas/internal.py`. It must agree with the checks above.

Approval is deliberately **not evaluated** while reception is unconfirmed. An approval given against unconfirmed evidence is not meaningful.

## 3. Decision logic

### Precedence

When several findings exist, the state is chosen by precedence:

`invalidated` > `hold` > `awaiting_approval` > `approved`

Within the same precedence, the first finding in evaluation order wins, so the reason is deterministic. `decide()` returns every finding, so the non-selected reasons remain visible.

### Outcome mapping

| Situation | Outcome | Reason |
|---|---|---|
| Plan, route or reservation expired; road state version changed; snapshot version changed; any evidence missing or expired | invalidated | STALE_DATA |
| Hospital readiness not ready; required service not ready; power unavailable with unknown backup | invalidated | SERVICE_UNAVAILABLE |
| Resource below demand | invalidated | INSUFFICIENT_CAPACITY |
| Reception rejected by the hospital | invalidated | REJECTED |
| Reception partial, uncertain, or missing a confirmed service | hold | SERVICE_UNAVAILABLE (or INSUFFICIENT_CAPACITY when count is short) |
| Confirmed count below plan, or confirmed count unknown | hold | INSUFFICIENT_CAPACITY, or INVALID_INPUT when unknown |
| Evidence observed after the evaluation time | hold | CONFLICT |
| Reception or approval for another incident, facility, plan version or response | hold / awaiting | CONFLICT (the mismatched object is not carried forward) |
| Reception missing (runtime only, see section 9) | hold | INVALID_INPUT |
| Human approval missing | awaiting_approval | APPROVAL_REQUIRED |
| Approval reference blank | awaiting_approval | APPROVAL_REQUIRED |
| Approval expired | awaiting_approval | STALE_DATA |
| Human explicitly declined, on a valid decision record | hold | REJECTED |
| Human declined, but the record is blank, outside its window or expired | awaiting_approval | the first timing or reference defect (APPROVAL_REQUIRED, CONFLICT or STALE_DATA); the decline is recorded as `approval.decline_not_honoured` |
| All checks pass and `approval_gate` agrees | approved | none |

Reception and approval are included in the output only when their identity matches the plan. A mismatched object is dropped, which keeps the shared `PreparationResult` validator satisfied.

### Evidence references (one definition)

`Decision.evidence_refs` is the sorted, unique set of source references of **trusted evidence**: objects that passed their identity, facility and validity-window checks and were used as a basis for the decision.

- Mismatched, stale, future-observed, expired or unexamined evidence is never listed. Those failures appear in `findings`.
- Fresh evidence that shows a shortfall (for example, a fresh resource below demand) **is** listed, because it is valid and was relied upon.
- Snapshot evidence (power, resources and services) is trusted only when the snapshot belongs to the plan's facility, its `snapshot_version` equals `plan.snapshot_version`, and the individual evidence is within its validity window. Evidence from a snapshot with a different version is never listed, even when it is fresh.
- Route and reservation are trusted only while the route is valid, the road state version matches and the reservation has not expired.
- Once the transport plan has expired, `evidence_refs` is empty.
- An approval is trusted only when its identity, non-blank reference, time window and expiry are all valid. Otherwise its reference is not listed.

`evidence_refs` is not a list of every object that was examined. It is the list of evidence the decision can rely on.

## 4. Lifecycle state machine

```
approved ──request_dispatch──► dispatch_requested ──record_dispatch_completed──► dispatched ──record_handover──► handed_over
```

Encoded as `LIFECYCLE_TRANSITIONS`. Any other transition raises `IllegalTransitionError`. Decision states (`hold`, `awaiting_approval`, `invalidated`) are terminal for the lifecycle and are never returned by the lifecycle functions.

- An approval is not a dispatch.
- An HTTP 202 or ACK is not a completed dispatch. The error message for an illegal handover says so.
- `prepare()` never returns `dispatch_requested`, `dispatched` or `handed_over`. The foundation LangGraph node forbids them.

### Temporal constraints

For a completed dispatch to be recorded:

`reception.observed_at ≤ approval.approved_at ≤ dispatched_at < approval.valid_until`
`dispatched_at ≤ now` and `dispatched_at < plan.valid_until`
`dispatched_at` matches the reserved resource.

For a handover to be recorded:

`dispatched_at ≤ arrival.completed_at ≤ now`
the arrival refers to the same dispatch, plan version, incident and facility.

## 5. Context and identity enforcement

Lifecycle functions check the **full** `Context` (incident, correlation id, scenario id, clock, schema version), not only `plan_id` and `plan_version`. A result from another plan version or context raises `StaleStateError`.

## 6. Idempotency

- `request_dispatch` is deterministic. The same input always returns the same result.
- Replaying an identical `record_dispatch_completed` or `record_handover` returns the existing result unchanged.
- A *different* dispatch or arrival for an already-recorded transition raises `LifecycleError`.
- Stale results are rejected by the state machine (an older state cannot make an illegal transition) and by the context check.

**Responsibility split:** H5 cannot store state or deduplicate messages across calls. The Coordinator must persist the latest result per plan version, pass that result to H5, and deduplicate inbound Hub messages. See section 10.

## 7. Reassessment

`invalidate(plan, reason_code, trigger_ref, failed_checks=None)` returns a `Reassessment`.

- **Without `failed_checks`:** all of H2, H3, H4. This matches the shared reassessment example.
- **Route, reservation, plan-expiry or road changes:** H3 and H4 only. H2 does not need to refresh hospital evidence for these.
- **Hospital evidence changes:** H2, H3 and H4.

`reassessment_actions(failed_checks)` returns human-readable recommendations, for example "H4: re-reserve transport capacity through C4 and reconcile the expired reservation". The shared `Reassessment` schema has no field for actions, so the Coordinator must present them separately.

After any dispatch has been requested or recorded, `needs_c4_reconciliation(result)` returns True. In that case the resource cannot simply be recalled. The Coordinator must reconcile with C4.

## 8. R12 medical waste

R12 is separate from patient transport.

`authorize_medical_waste` returns `authorized` only when all of the following hold:

- Inputs are valid. Identities are non-blank. `quantity_kg` and `dedicated_capacity_kg` are finite real numbers greater than zero. Booleans and strings are rejected. Invalid input is held with `INVALID_INPUT`.
- The dedicated medical waste service is available.
- The quantity is within dedicated capacity.
- Both hospital-operations and Waste operator approval references are present. Blank or whitespace-only references count as missing.
- The two approval references are distinct.
- No patient-transport approval reference is reused.

`verify_waste_completion` returns True only for a completed `task_status` from `waste` to `healthcare`, marked simulated, with matching `pickup_id`, a non-blank `collection_ref` and, when supplied, a matching correlation id. **This is task completion only. It does not establish that waste was collected.**

`assess_waste_completion` reports the two facts separately:

- `task_completed`: the result of `verify_waste_completion`.
- `collection_state`: the raw payload value, recorded but not interpreted.
- `collection_confirmed`: **always False** until the meaning of `collection_state` is agreed.
- `unresolved`: the open points a caller must not treat as verified.

The mock completion message carries `collection_state: simulated_scheduled`. A task that was completed but scheduled, not collected, is not presented as a confirmed collection.

## 9. Reported issues, fixes and regression tests

| # | Issue | Before | Fix | Test |
|---|---|---|---|---|
| 1 | Dispatch recorded before the human approval | accepted as `dispatched` | temporal check `dispatched_at ≥ approved_at` and `≥ reception.observed_at` | `test_bug1_*` |
| 2 | Negative waste quantity | `authorized` | finite positive check → `INVALID_INPUT` | `test_bug2_bug3_*` |
| 3 | NaN quantity | `authorized` | `math.isfinite` check → `INVALID_INPUT` | `test_bug2_bug3_*` |
| 4 | Only plan id and version compared on completion | accepted with a different correlation id | full `Context` equality → `StaleStateError` | `test_issue4_*` |
| 5 | Approval validity not checked at dispatch time | accepted after approval expiry | `dispatched_at < approval.valid_until` | `test_issue5_*` |
| 6 | Capacity not validated (negative, NaN, inf) | inf accepted; negative only held by accident | finite positive check → `INVALID_INPUT` | `test_issue6_*` |
| 7 | Whitespace-only approval references | accepted | strip and reject blank → `APPROVAL_REQUIRED` | `test_issue7_*` |
| 8 | Repeat processing of stale or duplicate state | not guarded inside H5 | FSM, idempotent replay, stale-state rejection (Coordinator still owns persistence) | `test_idempotent_*`, `test_conflicting_*`, `test_*stale*` |
| 9 | `evaluate()` details lost from the final result | only top reason kept | `decide()` returns all findings and evidence refs | `test_decision_explains_*`, `test_decision_lists_*` |
| 10 | Reassessment always full set | fixed H2, H3, H4 | adaptive targets and explicit actions; full set kept as default | `test_*reassesses*`, `test_reassessment_actions_*` |
| 11 | Edge cases not covered | 39 tests | boundaries, FSM exhaustive transitions, temporal order, waste validation | see test file |
| 12 | No standalone documentation | none | this file | — |

Each "Before" behaviour was reproduced with a probe against the earlier version of the module before the fix was applied.

### Review round 2 (summary)

- Evidence references now follow the single definition in section 3.
- A declined approval is honoured only when its decision record is valid: a non-blank reference, `approved_at` within the reception observation window and not in the future, and validity not expired. Otherwise the decline is not honoured, the state is awaiting_approval, and the finding `approval.decline_not_honoured` is recorded. This changes round-1 behaviour for a declined approval with a blank reference, with out-of-window timestamps, or with expired validity. Each of these now yields awaiting_approval rather than REJECTED.
- Snapshot evidence is trusted only for the plan's facility and `snapshot_version`. Evidence from a different snapshot version is excluded from `evidence_refs`. The decision state is unaffected, because the snapshot version mismatch already invalidates the plan.
- Lifecycle functions raise `LifecycleError` for a naive (timezone-unaware) clock, instead of `TypeError`.
- Waste completion reports task completion and collection status separately (`assess_waste_completion`).
- `record_handover` validates all seven shared `Handover` fields. The shared schema has no correlation, scenario, test-clock or schema-version field, so those cannot be checked from arrival evidence.

## 10. Requirements on the Coordinator and Hub Adapter

- Persist the latest `PreparationResult` per plan version and pass it to the lifecycle functions. H5 does not persist state.
- Deduplicate inbound Hub messages before calling H5.
- Supply completed C4 dispatch evidence as `DispatchResult`, with `dispatched_at` set from the completion message.
- Supply arrival evidence as `Handover`, with `completed_at` set from the verified arrival message.
- Present `reassessment_actions` alongside the `Reassessment` object.
- Check `needs_c4_reconciliation` before treating resources as recallable.

## 11. Limitations and open issues

1. **Waste `collection_state` is unresolved (needs team decision).** The mock `task_status` for `PICKUP-DEMO-01` has `status: completed` but `collection_state: simulated_scheduled`. H5 reports task completion and collection status separately. `collection_confirmed` stays False for every value until the waste team defines the completed collection state. Waste completion is therefore **not** fully verified.
2. **No shared R12 waste schema exists in `internal.py`.** `authorize_medical_waste` takes explicit arguments. Adding a shared model requires an approved contract change.
3. **No shared arrival or ACK schema.** `Handover` is used as arrival evidence and `DispatchResult` as dispatch evidence. Their origin is not verified by H5.
4. **Hub V3.0 conformance is partial.** The waste envelope fields used by `verify_waste_completion` match the mock envelope in `mock_integrations/waste_responses.json`. The official Hub catalog names `waste.medical_waste.collect` but no example fixture defines its `task_status` payload, so conformance is not verified.
5. **`uncertain` reception has no dedicated reason code.** It maps to `SERVICE_UNAVAILABLE`. A new code would change the shared `Reason` enum, which requires approval.
6. **Missing reception cannot reach `prepare()` through validated input**, because the shared schema requires it. The runtime hold path is tested by bypassing validation.
7. **Some power checks are defensive.** The shared schema already forbids `ready` readiness with unavailable power and unknown backup, so that rule rarely fires on valid input.
8. **Approval is not evaluated while reception is unconfirmed.** Deliberate, but the Coordinator should expect the approval finding to appear only after reception is resolved.
9. **Clock and time zones:** all evaluation uses `PreparationInput.now`. Nothing reads the system clock. All timestamps must be timezone-aware.

## 12. Contract compatibility

- No file under `backend/schemas/`, `contracts/`, `backend/workflows/`, `backend/hub_adapter.py`, `mock_integrations/` or any other agent module was modified.
- Shared models are imported and used as-is. Shared identifiers are preserved.
- The output of `prepare()` is validated by the shared `PreparationResult` model and is JSON-serialisable.
- The LangGraph node contract (`make_node`) is exercised by the integration tests.

## 13. Running the tests

From the repository root:

```bash
python -m pytest -q tests/test_h5_handover.py     # H5 only
python -m pytest -q                               # full suite
```

Dependencies: `requirements-backend.txt`, `requirements-contracts.txt`, `requirements-workflow.txt`. The full suite reads the CI placeholder variables `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` (see `.github/workflows/ci.yml`). The H5 tests do not contact a database.
