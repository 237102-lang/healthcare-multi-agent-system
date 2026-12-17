"""H5 Preparation & Handover tests. Behavioural checks, not fixture echo tests."""
import json
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas.internal import PreparationInput, PreparationResult, DispatchResult, Handover, approval_gate
from backend.agents.h5_handover import (
    prepare, evaluate, invalidate, request_dispatch, record_dispatch_completed,
    record_handover, needs_c4_reconciliation, authorize_medical_waste,
    verify_waste_completion, LifecycleError, REASSESSMENT_TARGETS,
)
from backend.workflows.graph import STAGES, Binding, make_node

ROOT = Path(__file__).resolve().parents[1]
ARRIVAL_CLOCK = '2026-12-05T10:50:00+02:00'


def load(name):
    return json.loads((ROOT / name).read_text(encoding='utf-8'))


def example(name):
    return load(f'contracts/examples/{name}')


def build(mutate=None):
    d = example('h5_input.json')
    if mutate:
        mutate(d)
    return PreparationInput.model_validate(d)


def checks(findings):
    return {f.check for f in findings}


def expire_hospital_evidence(d):
    for item in d['current_snapshot']['resources'] + d['current_snapshot']['services']:
        item['observed_at'] = '2026-12-05T10:30:00+02:00'
        item['valid_until'] = '2026-12-05T10:40:00+02:00'


# 1. Fully valid preparation input
def test_valid_input_is_approved_and_echoes_evidence():
    result = prepare(build())
    assert result.state == 'approved'
    assert result.reason_code is None
    assert result.reception.response_id == 'RESP-0001'
    assert result.approval.approval_ref == 'APR-LOCAL-HUMAN-01'
    assert result.dispatch is None and result.handover is None
    assert approval_gate(build())


# 2. Missing reception
def test_missing_reception_cannot_pass_schema():
    d = example('h5_input.json')
    del d['reception']
    with pytest.raises(ValidationError):
        PreparationInput.model_validate(d)


def test_missing_reception_at_runtime_holds_defensively():
    inp = build()
    broken = inp.model_construct(**{k: getattr(inp, k) for k in type(inp).model_fields if k != 'reception'})
    result = prepare(broken)
    assert result.state == 'hold'
    assert result.reason_code == 'INVALID_INPUT'
    assert result.reception is None


# 3-5. Reception status
def test_partial_reception_holds():
    def m(d): d['reception']['status'] = 'partial'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'SERVICE_UNAVAILABLE')


def test_rejected_reception_invalidates_with_rejected_reason():
    def m(d): d['reception']['status'] = 'rejected'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'REJECTED')


def test_uncertain_reception_holds_and_is_never_confirmed():
    def m(d): d['reception']['status'] = 'uncertain'
    result = prepare(build(m))
    assert result.state == 'hold'
    assert result.state != 'approved'


# 6. Wrong patient count
def test_confirmed_count_below_plan_holds_for_capacity():
    def m(d): d['reception']['confirmed_patient_count'] = 1
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'INSUFFICIENT_CAPACITY')
    assert 'reception.confirmed_patient_count' in checks(evaluate(build(m)))


# 7. Missing required medical services
def test_unconfirmed_required_service_holds():
    def m(d): d['reception']['confirmed_needs'] = ['emergency_department', 'emergency_surgery']
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'SERVICE_UNAVAILABLE')


# 8-9. Hospital snapshot staleness and expiry
def test_stale_snapshot_version_invalidates():
    def m(d): d['current_snapshot']['snapshot_version'] = 2
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'STALE_DATA')
    assert 'snapshot.snapshot_version' in checks(evaluate(build(m)))


def test_expired_hospital_evidence_invalidates():
    inp = build(expire_hospital_evidence)
    result = prepare(inp)
    assert (result.state, result.reason_code) == ('invalidated', 'STALE_DATA')
    assert any(c.startswith('resource.') for c in checks(evaluate(inp)))


def test_hospital_readiness_change_invalidates():
    def m(d): d['current_snapshot']['readiness'] = 'unavailable'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'SERVICE_UNAVAILABLE')


# 10. Changed road state version
def test_changed_road_state_invalidates():
    def m(d): d['current_road_state_version'] = 2
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('invalidated', 'STALE_DATA')
    assert 'road_state_version' in checks(evaluate(build(m)))


# 11. Expired route
def test_expired_route_invalidates():
    def m(d): d['now'] = '2026-12-05T10:53:00+02:00'
    findings = evaluate(build(m))
    assert 'route.valid_until' in checks(findings)
    assert prepare(build(m)).state == 'invalidated'


# 12. Expired reservation
def test_expired_reservation_invalidates():
    def m(d): d['now'] = '2026-12-05T10:53:00+02:00'
    assert 'reservation.expires_at' in checks(evaluate(build(m)))


# 13-15. Approval
def test_missing_approval_awaits_approval():
    def m(d): d['approval'] = None
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'APPROVAL_REQUIRED')
    assert result.reception is not None and result.approval is None


def test_approval_for_wrong_plan_version_is_not_carried_forward():
    def m(d): d['approval']['plan_version'] = 2
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'CONFLICT')
    assert result.approval is None


def test_approval_linked_to_other_reception_is_rejected():
    def m(d): d['approval']['response_id'] = 'RESP-OTHER'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'CONFLICT')
    assert result.approval is None
    assert 'approval.identity' in checks(evaluate(build(m)))


# 16. Successful approval validation
def test_successful_approval_validation_passes_all_checks():
    inp = build()
    assert evaluate(inp) == []
    assert prepare(inp).state == 'approved'


def test_explicitly_declined_approval_holds_as_rejected():
    def m(d): d['approval']['approved'] = False
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('hold', 'REJECTED')


def test_expired_approval_awaits_fresh_approval():
    def m(d): d['approval']['valid_until'] = '2026-12-05T10:43:00+02:00'; d['now'] = '2026-12-05T10:43:00+02:00'
    result = prepare(build(m))
    assert (result.state, result.reason_code) == ('awaiting_approval', 'STALE_DATA')


def test_decision_is_deterministic_and_json_serialisable():
    inp = build()
    a = prepare(inp).model_dump(mode='json')
    b = prepare(inp).model_dump(mode='json')
    assert a == b
    json.dumps(a)


# 17. ACK without completed dispatch
def test_dispatch_request_is_not_dispatched_and_cannot_hand_over():
    inp = build()
    requested = request_dispatch(inp)
    assert requested.state == 'dispatch_requested'
    assert requested.dispatch is None
    arrival = Handover(
        plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001', facility_id='FAC-DEMO-01',
        dispatch_id='DISP-X', completed_at=datetime.fromisoformat(ARRIVAL_CLOCK), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_handover(requested, arrival, datetime.fromisoformat(ARRIVAL_CLOCK))


def test_dispatch_request_is_refused_when_evidence_has_changed():
    def m(d): d['current_road_state_version'] = 2
    assert request_dispatch(build(m)).state == 'invalidated'


# 18. Completed dispatch without arrival
def test_completed_dispatch_without_arrival_is_not_handed_over():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-LOCAL-01', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='LOCAL-DISPATCH-01',
    )
    dispatched = record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))
    assert dispatched.state == 'dispatched'
    assert dispatched.handover is None
    assert needs_c4_reconciliation(dispatched)


def test_dispatch_for_wrong_resource_is_refused():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-X', resource_id='AMB-OTHER',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))


def test_dispatch_completion_requires_prior_dispatch_request():
    inp = build()
    approved = prepare(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-X', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_dispatch_completed(approved, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))


# 19. Successful handover after verified arrival
def test_handover_after_verified_arrival():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-LOCAL-01', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='LOCAL-DISPATCH-01',
    )
    dispatched = record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))
    arrival = Handover(
        plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001', facility_id='FAC-DEMO-01',
        dispatch_id='DISP-LOCAL-01', completed_at=datetime.fromisoformat(ARRIVAL_CLOCK), source_ref='LOCAL-ARRIVAL-01',
    )
    handed = record_handover(dispatched, arrival, datetime.fromisoformat(ARRIVAL_CLOCK))
    assert handed.state == 'handed_over'
    assert handed.handover.dispatch_id == 'DISP-LOCAL-01'
    PreparationResult.model_validate(handed.model_dump(mode='json'))


def test_handover_for_other_dispatch_is_refused():
    inp = build()
    requested = request_dispatch(inp)
    dispatch = DispatchResult(
        dispatch_id='DISP-LOCAL-01', resource_id='AMB-LOCAL-01',
        dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'), source_ref='X',
    )
    dispatched = record_dispatch_completed(requested, inp.plan, dispatch, datetime.fromisoformat('2026-12-05T10:43:00+02:00'))
    arrival = Handover(
        plan_id='PLAN-LOCAL-01', plan_version=1, incident_id='INC-20261205-0001', facility_id='FAC-DEMO-01',
        dispatch_id='DISP-OTHER', completed_at=datetime.fromisoformat(ARRIVAL_CLOCK), source_ref='X',
    )
    with pytest.raises(LifecycleError):
        record_handover(dispatched, arrival, datetime.fromisoformat(ARRIVAL_CLOCK))


# 20. Invalidation and reassessment
def test_invalidation_preserves_identity_and_targets_upstream_agents():
    inp = build(lambda d: d.update(current_road_state_version=2))
    result = prepare(inp)
    assert result.state == 'invalidated'
    reassessment = invalidate(inp.plan, result.reason_code, 'LOCAL-CLOSURE-01')
    assert reassessment.context.incident_id == 'INC-20261205-0001'
    assert reassessment.context.correlation_id == inp.plan.context.correlation_id
    assert (reassessment.plan_id, reassessment.plan_version) == ('PLAN-LOCAL-01', 1)
    assert reassessment.reason_code == 'STALE_DATA'
    assert reassessment.trigger_ref == 'LOCAL-CLOSURE-01'
    assert reassessment.targets == REASSESSMENT_TARGETS == ['H2', 'H3', 'H4']


def test_invalidation_output_matches_shared_reassessment_example_shape():
    inp = build()
    got = invalidate(inp.plan, 'STALE_DATA', 'LOCAL-CLOSURE-01').model_dump(mode='json')
    expected = example('h5_reassessment.json')
    assert got == expected


def test_reassessment_rejects_unknown_target_or_reason():
    inp = build()
    with pytest.raises(ValidationError):
        invalidate(inp.plan, 'UNKNOWN_REASON', 'X')


# 21. Medical waste without separate Waste operator approval
def test_medical_waste_without_waste_operator_approval_is_held():
    decision = authorize_medical_waste(
        pickup_id='PICKUP-DEMO-01', facility_id='FAC-DEMO-01', quantity_kg=10,
        dedicated_service=True, dedicated_capacity_kg=20,
        healthcare_approval_ref='APR-LOCAL-WASTE-001', waste_operator_approval_ref=None,
    )
    assert (decision.state, decision.reason_code) == ('hold', 'APPROVAL_REQUIRED')


def test_medical_waste_authorised_only_with_both_separate_approvals():
    fx = load('mock_integrations/local_waste_service.json')
    decision = authorize_medical_waste(
        pickup_id=fx['pickup_id'], facility_id='FAC-DEMO-01', quantity_kg=10,
        dedicated_service=fx['dedicated_service'], dedicated_capacity_kg=fx['dedicated_capacity_kg'],
        healthcare_approval_ref=fx['healthcare_approval_ref'],
        waste_operator_approval_ref=fx['waste_operator_approval_ref'],
    )
    assert decision.state == 'authorized'


def test_patient_reception_approval_cannot_authorise_medical_waste():
    decision = authorize_medical_waste(
        pickup_id='PICKUP-DEMO-01', facility_id='FAC-DEMO-01', quantity_kg=10,
        dedicated_service=True, dedicated_capacity_kg=20,
        healthcare_approval_ref='APR-LOCAL-HUMAN-01', waste_operator_approval_ref='APR-LOCAL-HUMAN-01',
        transport_approval_ref='APR-LOCAL-HUMAN-01',
    )
    assert (decision.state, decision.reason_code) == ('hold', 'CONFLICT')


def test_medical_waste_requires_dedicated_service_and_capacity():
    base = dict(pickup_id='P', facility_id='F', dedicated_capacity_kg=20,
                healthcare_approval_ref='A1', waste_operator_approval_ref='A2')
    assert authorize_medical_waste(quantity_kg=10, dedicated_service=False, **base).reason_code == 'SERVICE_UNAVAILABLE'
    assert authorize_medical_waste(quantity_kg=25, dedicated_service=True, **base).reason_code == 'INSUFFICIENT_CAPACITY'


def test_waste_completion_requires_completed_matching_task_status():
    msgs = load('mock_integrations/waste_responses.json')
    completed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'completed')
    failed = next(m for m in msgs if m['message_type'] == 'task_status' and m['status'] == 'failed')
    assert verify_waste_completion(completed, 'PICKUP-DEMO-01')
    assert not verify_waste_completion(completed, 'PICKUP-OTHER')
    assert not verify_waste_completion(failed, 'PICKUP-LOCAL-002')


# Shared workflow integration
def test_graph_node_accepts_prepare_output_for_approved_case():
    d = example('h5_input.json')
    node = make_node(STAGES[-1], Binding(lambda s: s['prep'], prepare))
    out = node({'context': d['plan']['context'], 'prep': d})
    assert out['workflow_status'] == 'review_complete'
    assert out['preparation_result']['state'] == 'approved'


def test_graph_node_holds_when_approval_missing():
    d = example('h5_input.json')
    d['approval'] = None
    node = make_node(STAGES[-1], Binding(lambda s: s['prep'], prepare))
    out = node({'context': d['plan']['context'], 'prep': d})
    assert out['workflow_status'] == 'hold'


def test_graph_rejects_dispatch_states_from_foundation_workflow():
    d = example('h5_input.json')
    dispatch_requested = request_dispatch(build())
    forced = PreparationResult(**{**dispatch_requested.model_dump(), 'state': 'dispatched',
                                  'dispatch': DispatchResult(dispatch_id='D', resource_id='AMB-LOCAL-01',
                                                             dispatched_at=datetime.fromisoformat('2026-12-05T10:43:00+02:00'),
                                                             source_ref='X')})
    node = make_node(STAGES[-1], Binding(lambda s: s['prep'], lambda x: forced))
    with pytest.raises(ValueError, match='cannot dispatch'):
        node({'context': d['plan']['context'], 'prep': d})
