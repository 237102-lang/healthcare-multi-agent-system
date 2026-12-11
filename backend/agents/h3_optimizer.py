"""Bounded, deterministic group allocation experiment. Not a transport plan."""
from collections import Counter
from backend.agents.h3_recommendation import _input_problem, _eligibility
from backend.schemas.internal import CandidateInput, RouteSet


def optimize_groups(data: CandidateInput, routes: RouteSet, road_version: int,
                    node_limit: int = 100_000) -> dict:
    """Maximize assigned patients, then minimize patient-weighted ETA.

    Groups are indivisible. Resources are shared across assignments. Search is
    exact if exhausted; otherwise report a feasible incumbent without claiming optimality.
    """
    req = data.requirements
    problem = _input_problem(data)
    if routes.context != req.context:
        problem = 'Workflow context mismatch'
    if not 1 <= node_limit <= 100_000:
        raise ValueError('Invalid node limit')
    if len(data.groups) > 12 or len(data.snapshots) > 20:
        problem = 'Experiment limited to 12 groups and 20 facilities'
    if problem:
        return dict(status='hold', reason=problem, optimal=False, assignments=[],
                    unassigned_patients=req.patient_count, nodes=0, exclusions=[])
    groups = sorted(data.groups, key=lambda g: (-g.patient_count, g.group_id))
    route_ids = Counter(r.route_id for r in routes.routes)
    failed = {r.facility_id for r in routes.failures}
    options, exclusions, remaining = {}, [], {}
    route_by_facility = {}
    for s in sorted(data.snapshots, key=lambda s:s.facility_id):
        fid = s.facility_id
        valid = [r for r in routes.routes if r.facility_id == fid and
                 route_ids[r.route_id] == 1 and r.road_state_version == road_version and
                 r.valid_until > data.now and r.geometry[0] == req.location and
                 r.geometry[-1] == s.location and fid not in failed]
        if valid:
            route_by_facility[fid] = min(valid, key=lambda r:(r.eta_s,r.route_id))
        remaining[fid] = {r.resource_type:r.available for r in s.resources if r.fresh(data.now)}
    for g in groups:
        options[g.group_id] = []
        # This derived view is used only to reuse the existing eligibility gates.
        view = data.model_copy(update={'requirements':req.model_copy(update={'care_needs':g.care_needs})})
        for s in sorted(data.snapshots,key=lambda s:s.facility_id):
            reason = _eligibility(s, view, g.resource_demand)
            if reason is None and s.facility_id not in route_by_facility:
                reason = 'No current valid route'
            if reason:
                exclusions.append(dict(group_id=g.group_id,facility_id=s.facility_id,reason=reason))
            else:
                options[g.group_id].append(s.facility_id)
        options[g.group_id].sort(key=lambda f:(route_by_facility[f].eta_s,f))
    suffix = [0]*(len(groups)+1)
    for i in range(len(groups)-1,-1,-1): suffix[i]=suffix[i+1]+groups[i].patient_count
    best_count, best_cost, best, nodes, truncated = 0, 0, [], 0, False
    def visit(i, count, cost, assignments):
        nonlocal best_count,best_cost,best,nodes,truncated
        if nodes >= node_limit:
            truncated=True; return
        nodes+=1
        if count > best_count or (count == best_count and cost < best_cost):
            best_count,best_cost,best=count,cost,list(assignments)
        if i==len(groups) or count+suffix[i]<best_count or (count+suffix[i]==best_count and cost>=best_cost): return
        g=groups[i]
        for fid in options[g.group_id]:
            if truncated: return
            cap=remaining[fid]
            if any(cap.get(k,0)<n for k,n in g.resource_demand.items()): continue
            for k,n in g.resource_demand.items(): cap[k]-=n
            r=route_by_facility[fid]
            assignments.append(dict(group_id=g.group_id,facility_id=fid,patient_count=g.patient_count,
                                    resource_demand=g.resource_demand,route_id=r.route_id,eta_s=r.eta_s))
            visit(i+1,count+g.patient_count,cost+g.patient_count*r.eta_s,assignments)
            assignments.pop()
            for k,n in g.resource_demand.items(): cap[k]+=n
        if not truncated: visit(i+1,count,cost,assignments)
    visit(0,0,0,[])
    return dict(status='complete' if best_count==req.patient_count else 'partial' if best_count else 'hold',
                optimal=not truncated, nodes=nodes, assignments=best, exclusions=exclusions,
                unassigned_patients=req.patient_count-best_count, patient_eta_seconds=best_cost,
                reason='Search limit reached; feasible incumbent only' if truncated else 'Exact search completed; experimental allocation only')
