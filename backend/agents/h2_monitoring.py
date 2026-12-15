"""H2 core: deterministic, explainable readiness from explicit evidence.

Academic simulation policy, not clinical validation. Forecasting, persistence,
energy event ingestion and scheduling are separate later stages.
"""
from backend.schemas.internal import HospitalInput, HospitalSnapshot, Readiness


def _power_readiness(data: HospitalInput) -> tuple[Readiness, list[str]]:
    p = data.power
    if not p.fresh(data.test_clock):
        return 'uncertain', ['POWER_EVIDENCE_NOT_CURRENT']
    if p.supply_state == 'unavailable' and p.backup_state == 'unavailable':
        return 'unavailable', ['SUPPLY_AND_BACKUP_UNAVAILABLE']
    # Consistent with H3's conservative eligibility policy. A backup flag
    # alone cannot establish how much usable power is available.
    if p.supply_state == 'unknown':
        return 'uncertain', ['SUPPLY_UNKNOWN']
    if p.supply_state != 'available' and p.backup_state != 'available':
        return 'uncertain', ['BACKUP_NOT_CONFIRMED']
    if p.available_kw is None:
        return 'uncertain', ['POWER_CAPACITY_UNKNOWN']
    if p.available_kw < data.critical_kw:
        return 'uncertain', ['POWER_BELOW_CRITICAL_LOAD']
    return 'ready', [] if p.supply_state == 'available' else ['BACKUP_DEPENDENT']


def monitor(data: HospitalInput, *, snapshot_version: int = 1) -> HospitalSnapshot:
    """Produce a snapshot at the input's explicit clock, without side effects.

    Version 1 is a standalone default; a future persistent store must allocate
    monotonically increasing versions per facility. Resource counts and service
    evidence are preserved, not inferred or refreshed by this function.
    """
    # Revalidate nested data even when a caller mutated a model's list in place.
    data = HospitalInput.model_validate(data.model_dump(mode='python'))
    now = data.test_clock
    power_state, alerts = _power_readiness(data)
    uncertain = power_state == 'uncertain'
    if not data.resources:
        alerts.append('NO_RESOURCE_EVIDENCE')
        uncertain = True
    if not data.services:
        alerts.append('NO_SERVICE_EVIDENCE')
        uncertain = True
    for r in sorted(data.resources, key=lambda x: x.resource_type):
        if not r.fresh(now):
            alerts.append(f'RESOURCE_NOT_CURRENT:{r.resource_type}')
            uncertain = True
        elif r.available == 0:
            alerts.append(f'RESOURCE_DEPLETED:{r.resource_type}')
    for s in sorted(data.services, key=lambda x: x.care_need):
        if not s.fresh(now):
            alerts.append(f'SERVICE_NOT_CURRENT:{s.care_need}')
            uncertain = True
        elif s.readiness != 'ready':
            alerts.append(f'SERVICE_{s.readiness.upper()}:{s.care_need}')
    ready_service = any(s.fresh(now) and s.readiness == 'ready' for s in data.services)
    all_services_unavailable = bool(data.services) and all(
        s.fresh(now) and s.readiness == 'unavailable' for s in data.services
    )
    # A facility-level ready status is not proof of every service or demand.
    # H3 must still check the specific service and capacity for each incident.
    if power_state == 'unavailable' or all_services_unavailable:
        readiness = 'unavailable'
    elif uncertain or not ready_service:
        readiness = 'uncertain'
    else:
        readiness = 'ready'
    return HospitalSnapshot(**data.model_dump(mode='python'),
                            snapshot_version=snapshot_version,
                            readiness=readiness, alerts=alerts, forecast=None)
