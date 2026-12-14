"""H3 research quality audit: seeded tiny cases and independent exhaustive oracle.
No DB, Hub, dispatch or shared-contract changes. Priorities are synthetic labels.
"""
from collections import Counter
from copy import deepcopy
from itertools import product
import json
from random import Random

import pytest

from backend.agents.h3_intelligence import compare
from backend.h3_research_api import stress_input, challenge_input
from backend.schemas.internal import CandidateInput, RouteSet


def make_case(seed):
    rng = Random(seed)
    inp, routes, version, _ = stress_input(10)
    raw, rr = inp.model_dump(mode='json'), routes.model_dump(mode='json')
    if seed % 2:
        s, r = deepcopy(raw['snapshots'][0]), deepcopy(rr['routes'][0])
        loc = {'lat': 31.535, 'lon': 35.105}
        s.update(facility_id='QUALITY-03', location=loc)
        r.update(facility_id='QUALITY-03', route_id='QUALITY-ROUTE-03')
        r['geometry'][-1] = loc
        raw['snapshots'].append(s)
        rr['routes'].append(r)
    raw['groups'] = []
    priorities = {}
    for i in range(3 + seed % 4):
        patients = rng.randint(1, 4)
        needs = ['emergency_department']
        demand = {'general_bed': patients}
        if rng.random() < .65:
            needs.append('icu_bed')
            demand['icu_bed'] = rng.randint(1, patients)
        if rng.random() < .45:
            needs.append('emergency_surgery')
            demand['operating_room'] = 1
        gid = f'QUALITY-{i:02d}'
        raw['groups'].append(dict(group_id=gid, patient_count=patients,
            care_needs=needs, resource_demand=demand, source_ref='QUALITY-SYNTHETIC'))
        priorities[gid] = rng.randrange(2)
    raw['requirements'].update(patient_count=sum(g['patient_count'] for g in raw['groups']),
        critical_count=0, care_needs=sorted({n for g in raw['groups'] for n in g['care_needs']}),
        source_ref='QUALITY-SYNTHETIC')
    for i, (s, r) in enumerate(zip(raw['snapshots'], rr['routes'])):
        caps = {'general_bed': rng.randint(0, 10), 'icu_bed': rng.randint(0, 5),
                'operating_room': rng.randint(0, 4)}
        for resource in s['resources']:
            if resource['resource_type'] in caps:
                n = caps[resource['resource_type']]
                resource.update(available=n, total=n+2)
        r['eta_s'] = rng.randint(60, 1200)
        if i == 0 and seed % 5 == 0:
            s['power'].update(supply_state='unknown', available_kw=None)
            s['readiness'] = 'uncertain'
        if i == 1 and seed % 4 == 0:
            rr['failures'].append({'facility_id':s['facility_id'], 'reason_code':'NO_ROUTE'})
        if i == 0 and seed % 6 == 1:
            r['road_state_version'] = version - 1
        if i == 1 and seed % 5 == 2:
            next(x for x in s['services'] if x['care_need']=='icu_bed')['readiness']='unavailable'
        if i == 0 and seed % 7 == 3:
            next(x for x in s['resources'] if x['resource_type']=='general_bed')['valid_until']=raw['now']
    return CandidateInput.model_validate(raw), RouteSet.model_validate(rr), version, priorities


def blocked_case():
    inp, routes, version, priorities = make_case(9)
    raw = routes.model_dump(mode='json')
    raw['routes'] = []
    raw['failures'] = [{'facility_id':s.facility_id,'reason_code':'NO_ROUTE'} for s in inp.snapshots]
    return inp, RouteSet.model_validate(raw), version, priorities


def independent_model(inp, routes, version, priorities):
    """Read contract models directly; never call prepare or _eligibility."""
    assert inp.requirements.assessment_state == 'structured'
    assert routes.context == inp.requirements.context
    now = inp.now
    assert now >= inp.requirements.context.test_clock
    groups = {g.group_id:g for g in inp.groups}
    snapshots = {s.facility_id:s for s in inp.snapshots}
    failed = {f.facility_id for f in routes.failures}
    counts = Counter(r.route_id for r in routes.routes)
    caps, eta, allowed = {}, {}, {}
    def fresh(item):
        return item.observed_at <= now < item.valid_until
    for f, s in snapshots.items():
        caps[f] = {r.resource_type:r.available for r in s.resources if fresh(r)}
        p = s.power
        if (s.test_clock > now or s.readiness != 'ready' or not fresh(p)
            or p.supply_state == 'unknown' or p.available_kw is None
            or p.available_kw < s.critical_kw
            or (p.supply_state != 'available' and p.backup_state != 'available')
            or f in failed):
            continue
        times = [r.eta_s for r in routes.routes if r.facility_id == f
            and counts[r.route_id] == 1 and r.road_state_version == version
            and r.valid_until > now and r.geometry[0] == inp.requirements.location
            and r.geometry[-1] == s.location]
        if times:
            eta[f] = min(times)
    for gid, g in groups.items():
        allowed[gid] = set()
        for f in eta:
            services = {s.care_need for s in snapshots[f].services if s.readiness=='ready' and fresh(s)}
            if set(g.care_needs) <= services and all(caps[f].get(k,0)>=n for k,n in g.resource_demand.items()):
                allowed[gid].add(f)
    return groups, caps, eta, allowed, priorities


def evaluate_assignment(pairs, model):
    groups, caps, eta, allowed, priorities = model
    used = Counter()
    seen = set()
    total = high = high_eta = all_eta = 0
    for gid, f in pairs:
        if gid in seen or f not in allowed[gid]:
            return None
        seen.add(gid)
        g = groups[gid]
        p = priorities.get(gid,0)
        total += g.patient_count
        high += g.patient_count*p
        high_eta += g.patient_count*p*eta[f]
        all_eta += g.patient_count*eta[f]
        for k, n in g.resource_demand.items():
            used[f,k] += n
            if used[f,k] > caps[f].get(k,0):
                return None
    return total, high, -high_eta, -all_eta


def oracle(model):
    groups, caps, _, _, _ = model
    # Enumerate every assignment including unassigned groups, not solver choices.
    best = (0,0,0,0)
    for values in product([None,*sorted(caps)], repeat=len(groups)):
        score = evaluate_assignment([(gid,f) for gid,f in zip(groups,values) if f is not None], model)
        if score is not None:
            best = max(best, score)
    return best


def validate_row(row, model, patient_count):
    assert row['assigned'] is not None
    groups, _, eta, _, priorities = model
    pairs = []
    for a in row['assignments']:
        gid, f = a['group_id'], a['facility_id']
        assert gid in groups and f in eta
        g = groups[gid]
        assert a['patients'] == g.patient_count
        assert a['priority'] == priorities.get(gid,0)
        assert a['eta_s'] == eta[f]
        assert a['resource_demand'] == g.resource_demand
        pairs.append((gid,f))
    measured = evaluate_assignment(pairs, model)
    assert measured is not None, 'Infeasible allocation'
    assert measured == (row['assigned'],row['priority_assigned'],
                        -row['priority_eta_seconds'],-row['patient_eta_seconds'])
    assert row['unassigned'] + row['assigned'] == patient_count
    return measured


@pytest.mark.parametrize('case', [*range(16),'greedy_trap','all_blocked'])
def test_quality_against_independent_oracle(case):
    args = challenge_input() if case=='greedy_trap' else blocked_case() if case=='all_blocked' else make_case(case)
    model = independent_model(*args)
    best = oracle(model)
    patient_count = args[0].requirements.patient_count
    result = compare(*args)
    rows = {r['engine']:r for r in result['rows']}
    assert set(rows) == {'greedy','branch_and_bound','cp_sat'}
    scores = {}
    for engine, row in rows.items():
        if engine=='cp_sat' and row['status']=='dependency_unavailable':
            assert row['assigned'] is None and not row['optimal']
            continue
        score = validate_row(row,model,patient_count)
        assert score <= best
        if row['optimal']:
            assert score == best, 'Incorrect optimality claim'
        scores[engine] = score
    assert rows['branch_and_bound']['optimal']
    assert scores['branch_and_bound'] == best
    if 'cp_sat' in scores:
        assert scores['cp_sat'] == best, 'Small CP-SAT case differs from exhaustive optimum'
    auto = compare(*args,mode='auto')
    auto_scores = {r['engine']:validate_row(r,model,patient_count) for r in auto['rows'] if r['assigned'] is not None}
    assert auto_scores[auto['selected_engine']] == best
    assert auto['selected_optimal']
    if case=='greedy_trap':
        assert scores['greedy'][0] == 2 and best[0] == 4
    if case=='all_blocked':
        assert best == (0,0,0,0)
    print('\nH3_QUALITY '+json.dumps(dict(case=case, patients=patient_count, groups=len(model[0]),
        hospitals=len(model[1]), oracle=best, greedy=scores['greedy'],
        greedy_patient_gap=best[0]-scores['greedy'][0], greedy_full_match=scores['greedy']==best,
        branch_and_bound=scores['branch_and_bound'], cp_sat=scores.get('cp_sat'),
        cp_sat_status=rows['cp_sat']['status'], cp_sat_proven=rows['cp_sat']['optimal'],
        auto_selected=auto['selected_engine'], auto=auto_scores[auto['selected_engine']],
        elapsed_ms={name:round(r['elapsed_ms'],3) for name,r in rows.items()}),sort_keys=True))


def test_cp_sat_dependency_available_for_complete_quality_audit():
    # Explicit skip is visible if research dependency is missing; never claim CP-SAT was tested then.
    pytest.importorskip('ortools.sat.python.cp_model', reason='Install requirements-h3-research.txt for CP-SAT evaluation')
