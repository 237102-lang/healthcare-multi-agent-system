"""H3 academic prototype: single-facility selection, no external side effects."""
from collections import Counter
from backend.schemas.internal import (
    Allocation, Candidate, CandidateInput, CandidateSet, Exclusion,
    HospitalSnapshot, RankedHospital, RankingInput, Recommendation,
)

ETA_WEIGHT = 0.7
CAPACITY_WEIGHT = 0.3
ETA_REFERENCE_SECONDS = 600  # proposed simulation policy; independent of other candidates


def _demand(data: CandidateInput) -> dict[str, int]:
    total: Counter[str] = Counter()
    for group in data.groups:
        total.update(group.resource_demand)
    return dict(total)


def _input_problem(data: CandidateInput) -> str | None:
    if data.requirements.assessment_state != 'structured':
        return 'Medical requirements need review'
    if data.now < data.requirements.context.test_clock:
        return 'Evaluation clock precedes incident context'
    if not data.groups or any(not g.resource_demand for g in data.groups):
        return 'Explicit resource demand required for every group'
    return None


def _eligibility(snapshot: HospitalSnapshot, data: CandidateInput,
                 demand: dict[str, int]) -> str | None:
    now = data.now
    if snapshot.test_clock > now:
        return 'Future snapshot'
    if snapshot.readiness != 'ready':
        return 'Hospital not ready'
    p = snapshot.power
    if not p.fresh(now):
        return 'Stale power evidence'
    # Conservative prototype policy: known adequate supply, or confirmed backup
    # with explicit sufficient power; unknown power never authorizes selection.
    if (p.supply_state == 'unknown' or
        (p.supply_state != 'available' and p.backup_state != 'available') or
        p.available_kw is None or p.available_kw < snapshot.critical_kw):
        return 'Power capacity not confirmed'
    services = {s.care_need: s for s in snapshot.services}
    for need in sorted(set(data.requirements.care_needs)):
        service = services.get(need)
        if service is None or service.readiness != 'ready' or not service.fresh(now):
            return f'Missing, unready or stale service: {need}'
    resources = {r.resource_type: r for r in snapshot.resources}
    for kind, quantity in sorted(demand.items()):
        resource = resources.get(kind)
        if resource is None or not resource.fresh(now):
            return f'Missing or stale resource: {kind}'
        if resource.available < quantity:
            return f'Insufficient capacity: {kind}'
    return None


def select_candidates(data: CandidateInput) -> CandidateSet:
    """Select only facilities that can support the entire explicit demand."""
    problem = _input_problem(data)
    demand = _demand(data)
    candidates, exclusions = [], []
    for snapshot in sorted(data.snapshots, key=lambda s: s.facility_id):
        reason = problem or _eligibility(snapshot, data, demand)
        if reason:
            exclusions.append(Exclusion(facility_id=snapshot.facility_id, reason=reason))
        else:
            candidates.append(Candidate(facility_id=snapshot.facility_id,
                                        location=snapshot.location,
                                        snapshot_version=snapshot.snapshot_version))
    return CandidateSet(context=data.requirements.context, origin=data.requirements.location,
                        candidates=candidates, exclusions=exclusions)


def rank_hospitals(data: RankingInput) -> Recommendation:
    """Recheck evidence and rank with current route data; propose one allocation."""
    inp = data.inputs
    req = inp.requirements
    exclusions = {e.facility_id: e for e in data.candidates.exclusions}
    refreshed = select_candidates(inp)
    exclusions.update({e.facility_id: e for e in refreshed.exclusions})
    def exclude(fid: str, reason: str) -> None:
        exclusions[fid] = Exclusion(facility_id=fid, reason=reason)
    def hold(reason: str) -> Recommendation:
        return Recommendation(context=req.context, decision_state='hold',
            patient_count=req.patient_count, ranked_hospitals=[], allocations=[],
            unassigned_patients=req.patient_count,
            exclusions=sorted(exclusions.values(), key=lambda e:e.facility_id), reason=reason)

    problem = _input_problem(inp)
    if problem:
        return hold(problem)
    if data.candidates.origin != req.location:
        return hold('Candidate origin mismatch')
    counts = Counter(c.facility_id for c in data.candidates.candidates)
    route_ids = Counter(r.route_id for r in data.routes.routes)
    eligible = {c.facility_id: c for c in refreshed.candidates}
    snapshots = {s.facility_id: s for s in inp.snapshots}
    failures = {f.facility_id for f in data.routes.failures}
    demand = _demand(inp)
    options = []
    for old in data.candidates.candidates:
        fid = old.facility_id
        if counts[fid] != 1:
            exclude(fid, 'Duplicate candidate'); continue
        current = eligible.get(fid)
        if current is None:
            if fid not in exclusions:
                exclude(fid, 'Snapshot missing or no longer eligible')
            continue
        if old != current:
            exclude(fid, 'Candidate snapshot version or location changed'); continue
        if fid in failures:
            exclude(fid, 'Route provider reported failure'); continue
        routes = [r for r in data.routes.routes if r.facility_id == fid
                  and route_ids[r.route_id] == 1
                  and r.road_state_version == data.current_road_state_version
                  and r.valid_until > inp.now
                  and r.geometry[0] == req.location
                  and r.geometry[-1] == current.location]
        if not routes:
            exclude(fid, 'No current valid route matching facility and origin'); continue
        route = min(routes, key=lambda r: (r.eta_s, r.route_id))
        resources = {r.resource_type: r for r in snapshots[fid].resources}
        # Bottleneck remaining capacity ratio among demanded resources.
        capacity = min((resources[k].available - n) / resources[k].total
                       for k,n in demand.items())
        options.append((current, route, capacity))
        exclusions.pop(fid, None)
    if not options:
        return hold('No eligible hospital with current route and sufficient capacity')

    scored = []
    for candidate, route, capacity in options:
        eta_score = 1 / (1 + route.eta_s / ETA_REFERENCE_SECONDS)
        score = ETA_WEIGHT*eta_score + CAPACITY_WEIGHT*capacity
        scored.append((score, candidate, route, capacity, eta_score))
    scored.sort(key=lambda x: (-x[0], x[2].eta_s, x[1].facility_id, x[2].route_id))
    ranked = [RankedHospital(facility_id=c.facility_id, route_id=r.route_id,
                snapshot_version=c.snapshot_version, score=score, rank=i,
                reason=f'ETA={r.eta_s}s; ETA score={eta:.4f}; remaining capacity score={cap:.4f}')
              for i,(score,c,r,cap,eta) in enumerate(scored,1)]
    return Recommendation(context=req.context, decision_state='proposed',
        patient_count=req.patient_count, ranked_hospitals=ranked,
        allocations=[Allocation(facility_id=ranked[0].facility_id,
            group_ids=[g.group_id for g in inp.groups], assigned_patients=req.patient_count,
            resource_demand=demand)], unassigned_patients=0,
        exclusions=sorted(exclusions.values(),key=lambda e:e.facility_id),
        reason='Single-facility proposal; reservation and approval are separate stages')
