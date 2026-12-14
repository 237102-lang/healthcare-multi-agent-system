"""H3 concurrency lab: real ranking, synthetic capacity ledger, no DB or dispatch.

The ledger is a TEST-ONLY coordinator. It is not a reservation implementation.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier, Lock
from uuid import UUID

import pytest
from pydantic import ValidationError

from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.schemas.internal import CandidateInput, RankingInput

EXAMPLES = Path(__file__).resolve().parents[1] / 'contracts' / 'examples'


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding='utf-8'))


def fixture(two_hospitals=False):
    raw = load('h3_candidate_input.json')
    # Only one incident's explicit ICU demand can be met per hospital.
    for resource in raw['snapshots'][0]['resources']:
        if resource['resource_type'] == 'icu_bed':
            resource['available'] = 1
    if two_hospitals:
        other = deepcopy(raw['snapshots'][0])
        other['facility_id'] = 'FAC-DEMO-02'
        other['location'] = {'lat': 31.531, 'lon': 35.101}
        raw['snapshots'].append(other)
    return raw


def incident_input(template, number):
    raw = deepcopy(template)
    ctx = raw['requirements']['context']
    ctx['incident_id'] = f'INC-CONCURRENT-{number:03d}'
    ctx['correlation_id'] = str(UUID(int=number, version=4))
    raw['groups'][0]['group_id'] = f'GROUP-CONCURRENT-{number:03d}'
    return raw


def ranking_input(raw):
    inp = CandidateInput.model_validate(raw)
    candidates = select_candidates(inp)
    base = load('h4_route_output.json')['routes'][0]
    routes = []
    for c in candidates.candidates:
        route = deepcopy(base)
        route['facility_id'] = c.facility_id
        route['route_id'] = f'ROUTE-{c.facility_id}'
        route['geometry'] = [inp.requirements.location.model_dump(mode='json'),
                             c.location.model_dump(mode='json')]
        route['eta_s'] = 300 if c.facility_id == 'FAC-DEMO-01' else 900
        routes.append(route)
    return RankingInput.model_validate({
        'inputs': inp, 'candidates': candidates,
        'routes': {'context': inp.requirements.context, 'routes': routes, 'failures': []},
        'current_road_state_version': 1,
    })


def recommend(raw):
    return rank_hospitals(ranking_input(raw))


def parallel(count, operation):
    barrier = Barrier(count)

    def worker(i):
        barrier.wait(timeout=15)
        return operation(i)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(worker, range(1, count + 1)))


class SimulatedCoordinator:
    """Local, test-only atomic refresh/rank/consume; never calls external systems."""
    def __init__(self, template):
        self.template = deepcopy(template)
        self.lock = Lock()

    def plan(self, number):
        with self.lock:
            # Recompute on fresh capacity while holding the same lock as consumption.
            result = recommend(incident_input(self.template, number))
            if result.decision_state == 'proposed':
                for allocation in result.allocations:
                    snapshot = next(s for s in self.template['snapshots']
                                    if s['facility_id'] == allocation.facility_id)
                    resources = {r['resource_type']: r for r in snapshot['resources']}
                    for kind, quantity in allocation.resource_demand.items():
                        assert resources[kind]['available'] >= quantity
                    for kind, quantity in allocation.resource_demand.items():
                        resources[kind]['available'] -= quantity
                    snapshot['snapshot_version'] += 1
            return result


def test_parallel_h3_recommendations_keep_incident_contexts_isolated():
    template = fixture(two_hospitals=True)
    before = deepcopy(template)
    results = parallel(8, lambda i: recommend(incident_input(template, i)))
    for i, rec in enumerate(results, 1):
        assert rec.context.incident_id == f'INC-CONCURRENT-{i:03d}'
        assert rec.context.correlation_id == UUID(int=i, version=4)
        assert rec.decision_state == 'proposed'
        assert rec.allocations[0].group_ids == [f'GROUP-CONCURRENT-{i:03d}']
        assert rec.allocations[0].assigned_patients == 2
        assert rec.allocations[0].facility_id == 'FAC-DEMO-01'
    assert len({r.context.correlation_id for r in results}) == 8
    assert template == before


def test_same_snapshot_proposals_can_compete_for_last_icu_bed():
    # This intentionally demonstrates the limitation of advisory H3 proposals.
    template = fixture()
    results = parallel(2, lambda i: recommend(incident_input(template, i)))
    assert all(r.decision_state == 'proposed' for r in results)
    assert all(r.allocations[0].facility_id == 'FAC-DEMO-01' for r in results)
    requested = sum(r.allocations[0].resource_demand['icu_bed'] for r in results)
    available = next(r['available'] for r in template['snapshots'][0]['resources']
                     if r['resource_type'] == 'icu_bed')
    assert requested == 2 and available == 1


@pytest.mark.parametrize('two_hospitals, expected_proposals', [(False, 1), (True, 2)])
def test_test_only_atomic_coordinator_prevents_capacity_overcommit(two_hospitals,
                                                                  expected_proposals):
    template = fixture(two_hospitals=two_hospitals)
    before = deepcopy(template)
    coordinator = SimulatedCoordinator(template)
    results = parallel(8, coordinator.plan)
    proposed = [r for r in results if r.decision_state == 'proposed']
    held = [r for r in results if r.decision_state == 'hold']
    assert len(proposed) == expected_proposals
    assert len(held) == 8 - expected_proposals
    assert {r.allocations[0].facility_id for r in proposed} == {
        s['facility_id'] for s in template['snapshots']}
    assert all(r.unassigned_patients == 2 and not r.allocations for r in held)
    assert sum(r.unassigned_patients for r in results) + sum(
        a.assigned_patients for r in results for a in r.allocations) == 16
    # Verify ALL resource types, not just ICU, against initial demand/capacity.
    for original, current in zip(template['snapshots'], coordinator.template['snapshots']):
        assert current['snapshot_version'] == original['snapshot_version'] + 1
        for initial, final in zip(original['resources'], current['resources']):
            consumed = sum(a.resource_demand.get(initial['resource_type'], 0)
                           for r in proposed for a in r.allocations
                           if a.facility_id == original['facility_id'])
            assert final['available'] == initial['available'] - consumed >= 0
    assert template == before


def test_ranking_rejects_cross_incident_candidate_or_route_context():
    first = ranking_input(incident_input(fixture(), 1))
    second = ranking_input(incident_input(fixture(), 2))
    for key in ('candidates', 'routes'):
        wrong = first.model_dump(mode='json')
        wrong[key] = getattr(second, key).model_dump(mode='json')
        with pytest.raises(ValidationError, match='workflow mismatch'):
            RankingInput.model_validate(wrong)
