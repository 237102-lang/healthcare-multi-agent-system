"""H5 - Preparation & Handover Agent.

Deterministic evidence evaluation and lifecycle state management for one
transport plan/version. The module is stateless and performs no external
action: it does not create or simulate approvals, does not send Hub requests,
does not dispatch resources and does not record arrivals on its own. The
Coordinator and Hub Adapter own those actions and call the lifecycle
functions below with the evidence they received.

No LLM is used. Reception free text is never parsed; only structured
Reception fields are evaluated.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from backend.schemas.internal import (
    PreparationInput,
    PreparationResult,
    TransportPlan,
    Reason,
    Reassessment,
    Reception,
    Approval,
    HospitalSnapshot,
    DispatchResult,
    Handover,
    Evidence,
    approval_gate,
)

Outcome = Literal['invalidate', 'hold', 'awaiting_approval']

# Precedence when several findings exist: invalidation beats hold, which beats
# waiting for approval. Ties resolve to the first finding in evaluation order.
_PRECEDENCE = {'invalidate': 3, 'hold': 2, 'awaiting_approval': 1}
_STATE_FOR_OUTCOME = {
    'invalidate': 'invalidated',
    'hold': 'hold',
    'awaiting_approval': 'awaiting_approval',
}

# Invalidation does not know which evidence failed, so the conservative
# reassessment set is always all three upstream agents.
REASSESSMENT_TARGETS = ['H2', 'H3', 'H4']


class LifecycleError(ValueError):
    """A lifecycle transition was requested without the evidence it requires."""


@dataclass(frozen=True)
class Finding:
    outcome: Outcome
    code: Reason
    check: str
    detail: str


@dataclass(frozen=True)
class WasteDecision:
    state: Literal['hold', 'authorized']
    reason_code: Reason | None
    pickup_id: str
    facility_id: str


# ---------------------------------------------------------------------------
# Evidence helpers
# ---------------------------------------------------------------------------

def _time_state(ev: Evidence, now: datetime) -> Literal['fresh', 'expired', 'future']:
    if now >= ev.valid_until:
        return 'expired'
    if ev.observed_at > now:
        return 'future'
    return 'fresh'


def _same_plan(obj, plan: TransportPlan) -> bool:
    """Reception and Approval both carry plan and incident identity fields."""
    return (
        obj.plan_id,
        obj.plan_version,
        obj.incident_id,
        obj.facility_id,
    ) == (
        plan.plan_id,
        plan.plan_version,
        plan.context.incident_id,
        plan.facility_id,
    )


def _plan_findings(data: PreparationInput) -> list[Finding]:
    plan, now = data.plan, data.now
    out: list[Finding] = []
    if now < plan.context.test_clock:
        out.append(Finding('hold', 'INVALID_INPUT', 'now', 'evaluation time precedes scenario clock'))
    if now >= plan.valid_until:
        out.append(Finding('invalidate', 'STALE_DATA', 'plan.valid_until', 'transport plan expired'))
    if now >= plan.route.valid_until:
        out.append(Finding('invalidate', 'STALE_DATA', 'route.valid_until', 'route expired'))
    if now >= plan.reservation.expires_at:
        out.append(Finding('invalidate', 'STALE_DATA', 'reservation.expires_at', 'transport reservation expired'))
    if data.current_road_state_version != plan.route.road_state_version:
        out.append(Finding(
            'invalidate', 'STALE_DATA', 'road_state_version',
            f'road state changed {plan.route.road_state_version} -> {data.current_road_state_version}',
        ))
    return out


def _snapshot_findings(plan: TransportPlan, snap: HospitalSnapshot, now: datetime) -> list[Finding]:
    if snap.facility_id != plan.facility_id:
        return [Finding('hold', 'CONFLICT', 'snapshot.facility_id', 'snapshot belongs to another facility')]

    out: list[Finding] = []
    if snap.snapshot_version != plan.snapshot_version:
        out.append(Finding(
            'invalidate', 'STALE_DATA', 'snapshot.snapshot_version',
            f'plan built on snapshot {plan.snapshot_version}, current is {snap.snapshot_version}',
        ))
    if snap.readiness != 'ready':
        out.append(Finding('invalidate', 'SERVICE_UNAVAILABLE', 'snapshot.readiness', 'hospital readiness is not ready'))

    resources = {r.resource_type: r for r in snap.resources}
    for rtype, need in plan.resource_demand.items():
        r = resources.get(rtype)
        if r is None or _time_state(r, now) != 'fresh':
            out.append(Finding('invalidate', 'STALE_DATA', f'resource.{rtype}', 'resource evidence missing or not fresh'))
        elif r.available < need:
            out.append(Finding(
                'invalidate', 'INSUFFICIENT_CAPACITY', f'resource.{rtype}',
                f'available {r.available} below demand {need}',
            ))

    services = {s.care_need: s for s in snap.services}
    for need in plan.care_needs:
        s = services.get(need)
        if s is None or _time_state(s, now) != 'fresh':
            out.append(Finding('invalidate', 'STALE_DATA', f'service.{need}', 'service evidence missing or not fresh'))
        elif s.readiness != 'ready':
            out.append(Finding('invalidate', 'SERVICE_UNAVAILABLE', f'service.{need}', f'service readiness {s.readiness}'))

    power = snap.power
    if _time_state(power, now) != 'fresh':
        out.append(Finding('invalidate', 'STALE_DATA', 'power', 'power evidence missing or not fresh'))
    elif power.supply_state == 'unavailable' and power.backup_state == 'unknown':
        out.append(Finding('invalidate', 'SERVICE_UNAVAILABLE', 'power', 'power unavailable with unknown backup'))
    return out


def _reception_findings(plan: TransportPlan, rec: Reception | None, now: datetime) -> list[Finding]:
    if rec is None:
        return [Finding('hold', 'INVALID_INPUT', 'reception.missing', 'no hospital reception evidence')]
    if not _same_plan(rec, plan):
        return [Finding('hold', 'CONFLICT', 'reception.identity', 'reception refers to another incident, facility or plan version')]

    state = _time_state(rec, now)
    if state == 'future':
        return [Finding('hold', 'CONFLICT', 'reception.observed_at', 'reception observed after evaluation time')]
    if state == 'expired':
        return [Finding('invalidate', 'STALE_DATA', 'reception.valid_until', 'reception evidence expired')]

    count_short = rec.confirmed_patient_count is not None and rec.confirmed_patient_count < plan.patient_count
    if rec.status == 'rejected':
        return [Finding('invalidate', 'REJECTED', 'reception.status', 'hospital rejected the plan')]
    if rec.status == 'partial':
        code: Reason = 'INSUFFICIENT_CAPACITY' if count_short else 'SERVICE_UNAVAILABLE'
        return [Finding('hold', code, 'reception.status', 'partial reception is not confirmed')]
    if rec.status == 'uncertain':
        return [Finding('hold', 'SERVICE_UNAVAILABLE', 'reception.status', 'hospital reception is uncertain')]

    # status == 'confirmed'
    if rec.confirmed_patient_count is None:
        return [Finding('hold', 'INVALID_INPUT', 'reception.confirmed_patient_count', 'confirmed count is unknown')]
    if count_short:
        return [Finding(
            'hold', 'INSUFFICIENT_CAPACITY', 'reception.confirmed_patient_count',
            f'confirmed {rec.confirmed_patient_count} below plan {plan.patient_count}',
        )]
    missing = sorted(set(plan.care_needs) - set(rec.confirmed_needs))
    if missing:
        return [Finding('hold', 'SERVICE_UNAVAILABLE', 'reception.confirmed_needs', f'unconfirmed services: {missing}')]
    return []


def _approval_findings(plan: TransportPlan, rec: Reception, appr: Approval | None, now: datetime) -> list[Finding]:
    if appr is None:
        return [Finding('awaiting_approval', 'APPROVAL_REQUIRED', 'approval.missing', 'human approval not provided')]
    if not _same_plan(appr, plan) or appr.response_id != rec.response_id:
        return [Finding(
            'awaiting_approval', 'CONFLICT', 'approval.identity',
            'approval refers to another plan version, facility, incident or reception',
        )]
    if not appr.approved:
        return [Finding('hold', 'REJECTED', 'approval.approved', 'human approval explicitly declined')]
    if appr.approved_at > now or appr.approved_at < rec.observed_at:
        return [Finding('awaiting_approval', 'CONFLICT', 'approval.approved_at', 'approval time outside evidence window')]
    if now >= appr.valid_until:
        return [Finding('awaiting_approval', 'STALE_DATA', 'approval.valid_until', 'approval expired')]
    return []


# ---------------------------------------------------------------------------
# Evidence evaluation and decision
# ---------------------------------------------------------------------------

def evaluate(data: PreparationInput) -> list[Finding]:
    """Return every failed check in deterministic order. Empty list means all evidence passes."""
    plan, now = data.plan, data.now
    findings = _plan_findings(data)
    findings += _snapshot_findings(plan, data.current_snapshot, now)

    rec = getattr(data, 'reception', None)
    rec_findings = _reception_findings(plan, rec, now)
    findings += rec_findings
    if not rec_findings and rec is not None:
        findings += _approval_findings(plan, rec, getattr(data, 'approval', None), now)

    # Final deterministic gate from the shared contract. Must agree with the checks above.
    if not findings and not approval_gate(data):
        findings.append(Finding('hold', 'CONFLICT', 'approval_gate', 'shared approval gate rejected evidence'))
    return findings


def prepare(data: PreparationInput) -> PreparationResult:
    """Decide the preparation state for one plan version.

    Returns only hold, awaiting_approval, approved or invalidated. Dispatch and
    handover states are produced by the lifecycle functions, never here, because
    the foundation workflow forbids them.
    """
    plan = data.plan
    findings = evaluate(data)

    rec = getattr(data, 'reception', None)
    appr = getattr(data, 'approval', None)
    kept_rec = rec if rec is not None and _same_plan(rec, plan) else None
    kept_appr = (
        appr
        if appr is not None and _same_plan(appr, plan) and kept_rec is not None and appr.response_id == kept_rec.response_id
        else None
    )

    if not findings:
        state, reason = 'approved', None
    else:
        top = max(findings, key=lambda f: _PRECEDENCE[f.outcome])
        state, reason = _STATE_FOR_OUTCOME[top.outcome], top.code

    return PreparationResult(
        context=plan.context,
        plan_id=plan.plan_id,
        plan_version=plan.plan_version,
        state=state,
        reception=kept_rec,
        approval=kept_appr,
        reason_code=reason,
    )


def invalidate(plan: TransportPlan, reason_code: Reason, trigger_ref: str) -> Reassessment:
    """Build the reassessment request for an invalidated plan version."""
    return Reassessment(
        context=plan.context,
        plan_id=plan.plan_id,
        plan_version=plan.plan_version,
        reason_code=reason_code,
        trigger_ref=trigger_ref,
        targets=list(REASSESSMENT_TARGETS),
    )


# ---------------------------------------------------------------------------
# Dispatch and handover lifecycle (evidence checks only; no external action)
# ---------------------------------------------------------------------------

def _with_state(result: PreparationResult, **changes) -> PreparationResult:
    return PreparationResult(**{**result.model_dump(), **changes})


def request_dispatch(data: PreparationInput) -> PreparationResult:
    """Re-check all evidence immediately before dispatch.

    Only an approved result may move to dispatch_requested. Nothing is sent here;
    the Coordinator/Adapter performs the request and must still treat the
    result as unconfirmed until completion evidence arrives.
    """
    result = prepare(data)
    if result.state != 'approved':
        return result
    return _with_state(result, state='dispatch_requested')


def record_dispatch_completed(
    result: PreparationResult,
    plan: TransportPlan,
    dispatch: DispatchResult,
    now: datetime,
) -> PreparationResult:
    """Record completed dispatch evidence. Requires dispatch_requested state."""
    if (result.plan_id, result.plan_version) != (plan.plan_id, plan.plan_version):
        raise LifecycleError('dispatch evidence refers to another plan version')
    if result.state != 'dispatch_requested':
        raise LifecycleError(f'completed dispatch requires dispatch_requested, got {result.state}')
    if dispatch.resource_id != plan.reservation.resource_id:
        raise LifecycleError('dispatched resource does not match the reserved resource')
    if dispatch.dispatched_at > now:
        raise LifecycleError('dispatch time is in the future')
    if now >= plan.valid_until:
        raise LifecycleError('plan expired before dispatch completion; reconcile with C4')
    return _with_state(result, state='dispatched', dispatch=dispatch)


def record_handover(result: PreparationResult, arrival: Handover, now: datetime) -> PreparationResult:
    """Record handover only after verified arrival evidence for a completed dispatch."""
    if result.state != 'dispatched' or result.dispatch is None:
        raise LifecycleError(
            f'handover requires a completed dispatch, got {result.state}; '
            'an approval, dispatch request or ACK is not proof of dispatch'
        )
    if arrival.dispatch_id != result.dispatch.dispatch_id:
        raise LifecycleError('arrival evidence refers to another dispatch')
    if result.reception is None or (arrival.plan_id, arrival.plan_version, arrival.incident_id, arrival.facility_id) != (
        result.plan_id, result.plan_version, result.context.incident_id, result.reception.facility_id
    ):
        raise LifecycleError('arrival evidence refers to another plan, incident or facility')
    if arrival.completed_at < result.dispatch.dispatched_at or arrival.completed_at > now:
        raise LifecycleError('arrival time is outside the dispatch window')
    return _with_state(result, state='handed_over', handover=arrival)


def needs_c4_reconciliation(result: PreparationResult) -> bool:
    """True when a resource may already be moving, so it cannot simply be recalled."""
    return result.state in ('dispatch_requested', 'dispatched', 'handed_over')


# ---------------------------------------------------------------------------
# R12 medical waste (separate from patient transport)
# ---------------------------------------------------------------------------

def authorize_medical_waste(
    *,
    pickup_id: str,
    facility_id: str,
    quantity_kg: float,
    dedicated_service: bool,
    dedicated_capacity_kg: float,
    healthcare_approval_ref: str | None,
    waste_operator_approval_ref: str | None,
    transport_approval_ref: str | None = None,
) -> WasteDecision:
    """Decide whether a medical waste collection may proceed.

    Requires the dedicated medical waste service, hospital-operations approval
    and a separate Waste operator approval. Ordinary patient-transport or
    reception approval never satisfies this check.
    """
    def hold(code: Reason) -> WasteDecision:
        return WasteDecision('hold', code, pickup_id, facility_id)

    if not dedicated_service:
        return hold('SERVICE_UNAVAILABLE')
    if quantity_kg > dedicated_capacity_kg:
        return hold('INSUFFICIENT_CAPACITY')
    if not healthcare_approval_ref or not waste_operator_approval_ref:
        return hold('APPROVAL_REQUIRED')
    if transport_approval_ref and transport_approval_ref in (healthcare_approval_ref, waste_operator_approval_ref):
        return hold('CONFLICT')
    if healthcare_approval_ref == waste_operator_approval_ref:
        return hold('CONFLICT')
    return WasteDecision('authorized', None, pickup_id, facility_id)


def verify_waste_completion(message: dict, pickup_id: str) -> bool:
    """True only for a completed Hub task_status for this pickup and collection reference."""
    payload = message.get('payload') or {}
    return (
        message.get('message_type') == 'task_status'
        and message.get('status') == 'completed'
        and message.get('simulated') is True
        and payload.get('task_type') == 'waste.medical_waste.collect'
        and payload.get('pickup_id') == pickup_id
        and isinstance(payload.get('collection_ref'), str)
        and bool(payload.get('collection_ref'))
    )
