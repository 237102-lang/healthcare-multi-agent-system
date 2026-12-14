"""Reproducible H3 core load lab; synthetic inputs, no API, database or dispatch.
Run: python -m pytest tests/test_h3_stress_performance.py -q -s
Timings include fixture cloning, schema validation, selection, ranking and checks;
exclude queue waiting per incident. Throughput includes executor scheduling.
Independent incidents do not consume a shared resource ledger.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import math
from pathlib import Path
import platform
from statistics import mean, median
from time import perf_counter
import tracemalloc
from uuid import UUID

import pytest

from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.schemas.internal import CandidateInput, RankingInput

EXAMPLES = Path(__file__).resolve().parents[1] / 'contracts' / 'examples'
SIZES = (10, 50, 100, 500, 1000)
FACILITIES = 5


@pytest.fixture(scope='module')
def templates():
    raw = json.loads((EXAMPLES / 'h3_candidate_input.json').read_text(encoding='utf-8'))
    route = json.loads((EXAMPLES / 'h4_route_output.json').read_text(encoding='utf-8'))['routes'][0]
    original = raw['snapshots'][0]
    raw['snapshots'] = []
    for j in range(FACILITIES):
        snapshot = deepcopy(original)
        snapshot['facility_id'] = f'FAC-STRESS-{j:02d}'
        snapshot['location'] = {'lat': 31.53 + j * 0.001, 'lon': 35.1}
        raw['snapshots'].append(snapshot)
    return raw, route


def exercise(templates, i):
    """Three proposal cases (rotating fastest facility), two distinct HOLD causes."""
    raw = deepcopy(templates[0])
    ctx = raw['requirements']['context']
    ctx['incident_id'] = f'INC-STRESS-{i:05d}'
    ctx['correlation_id'] = str(UUID(int=i+1, version=4))
    group = raw['groups'][0]
    group['group_id'] = f'GROUP-STRESS-{i:05d}'
    case = i % 5
    winner = (i // 5 + case) % FACILITIES
    if case == 0:
        for s in raw['snapshots']:
            for resource in s['resources']:
                if resource['resource_type'] == 'icu_bed':
                    resource['available'] = 0
    inp = CandidateInput.model_validate(raw)
    candidates = select_candidates(inp)
    routes = []
    for candidate in candidates.candidates:
        route = deepcopy(templates[1])
        j = int(candidate.facility_id.rsplit('-', 1)[1])
        route.update(facility_id=candidate.facility_id,
                     route_id=f'ROUTE-STRESS-{i}-{j}',
                     geometry=[inp.requirements.location.model_dump(mode='json'),
                               candidate.location.model_dump(mode='json')],
                     eta_s=60 if j == winner else 600 + 30*j,
                     road_state_version=0 if case == 1 else 1)
        routes.append(route)
    result = rank_hospitals(RankingInput.model_validate({
        'inputs': inp, 'candidates': candidates,
        'routes': {'context': ctx, 'routes': routes, 'failures': []},
        'current_road_state_version': 1,
    }))
    assert result.context == inp.requirements.context
    assert result.patient_count == 2
    if case in (0, 1):
        assert result.decision_state == 'hold'
        assert not result.allocations and not result.ranked_hospitals
        assert result.unassigned_patients == 2
        assert len(candidates.candidates) == (0 if case == 0 else FACILITIES)
        assert len(result.exclusions) == FACILITIES
    else:
        assert result.decision_state == 'proposed'
        assert result.unassigned_patients == 0
        assert len(result.allocations) == 1
        a = result.allocations[0]
        assert a.facility_id == f'FAC-STRESS-{winner:02d}'
        assert a.group_ids == [group['group_id']]
        assert a.assigned_patients == 2
        assert a.resource_demand == group['resource_demand']
        assert len(result.ranked_hospitals) == FACILITIES
        assert [r.rank for r in result.ranked_hospitals] == list(range(1, FACILITIES+1))
        assert result.ranked_hospitals[0].facility_id == a.facility_id
        assert all(a.score >= b.score for a, b in zip(result.ranked_hospitals, result.ranked_hospitals[1:]))
    return result.decision_state


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


@pytest.mark.parametrize('workers', [1, 8])
@pytest.mark.parametrize('count', SIZES)
def test_h3_core_load(templates, count, workers):
    before = deepcopy(templates)
    exercise(templates, 0)  # warmup excluded from measured batch

    def timed(i):
        start = perf_counter()
        try:
            state = exercise(templates, i)
            error = None
        except Exception as exc:
            state = 'error'
            error = f'{type(exc).__name__}: {exc}'
        return (perf_counter() - start) * 1000, state, error

    start = perf_counter()
    if workers == 1:
        rows = [timed(i) for i in range(count)]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(timed, range(count)))
    elapsed = perf_counter() - start
    times = [x[0] for x in rows]
    proposed = sum(x[1] == 'proposed' for x in rows)
    held = sum(x[1] == 'hold' for x in rows)
    errors = [x[2] for x in rows if x[2] is not None]
    report = dict(incidents=count, workers=workers, hospitals=FACILITIES,
                  proposed=proposed, hold=held, errors=len(errors),
                  elapsed_s=round(elapsed, 4), requests_per_s=round(count/elapsed, 2),
                  mean_ms=round(mean(times), 3), p50_ms=round(median(times), 3),
                  p95_ms=round(p95(times), 3), max_ms=round(max(times), 3))
    print('\nH3_LOAD ' + json.dumps(report, sort_keys=True), flush=True)
    assert not errors, errors[:5]
    assert (proposed, held) == (3*count//5, 2*count//5)
    assert templates == before


def test_h3_python_memory_profile(templates):
    # Separate from timing because tracemalloc changes performance.
    # Results are not retained and this is NOT process RSS or native allocations.
    exercise(templates, 0)
    assert not tracemalloc.is_tracing(), 'Run memory profile without external tracemalloc'
    tracemalloc.start()
    try:
        for i in range(1000):
            exercise(templates, i)
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    print('\nH3_MEMORY ' + json.dumps(dict(incidents=1000, workers=1,
          current_python_kib=round(current/1024, 2), peak_python_kib=round(peak/1024, 2),
          python=platform.python_version(), platform=platform.system())), flush=True)
    assert peak >= current >= 0
