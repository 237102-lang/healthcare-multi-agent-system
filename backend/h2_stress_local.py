"""Offline synthetic scale and correctness benchmark for adaptive monitoring.

No network, database, scheduler threads, model training or external delivery.
Scale uses copies of the ten local facilities, not new real hospital records.
"""
import argparse
import json
import math
from datetime import timedelta
from time import perf_counter
from pathlib import Path

from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h2_sources import from_csv, demo_services
from backend.h2_scheduler_local import CLOCK, ScheduledReplay

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def make_inputs(size):
    if type(size) is not int or not 10 <= size <= 1000 or size % 10:
        raise ValueError('Size must be a multiple of 10, between 10 and 1000')
    base = from_csv(now=CLOCK, services=demo_services())
    require(len(base) == 10, 'Expected ten source fixtures')
    snapshots = []
    for j in range(size // 10):
        for s in base:
            row = s.model_dump()
            if j:
                row['facility_id'] = f'STRESS-{j:03d}-{s.facility_id}'
            snapshots.append(type(s).model_validate(row))
    forecasts = {s.facility_id: dict(facility_id=s.facility_id,
        predicted_at=CLOCK-timedelta(minutes=42), target_at=CLOCK+timedelta(minutes=18),
        horizon_minutes=60, occupancy_rate=.65, model_ref='synthetic-stress') for s in snapshots}
    anomalies = {s.facility_id: dict(facility_id=s.facility_id,
        observed_at=CLOCK-timedelta(minutes=42), model_ref='synthetic-stress',
        anomaly_score=.5, threshold=.6, flagged=False, advisory_only=True) for s in snapshots}
    return snapshots, forecasts, anomalies


def benchmark(size):
    snapshots, forecasts, anomalies = make_inputs(size)
    t = [0.0]
    start = perf_counter()
    worker = AdaptiveMonitor(snapshots, forecasts=forecasts, anomalies=anomalies)
    replay = ScheduledReplay(worker, start=CLOCK, timer=lambda:t[0])
    init_ms = (perf_counter()-start)*1000
    event = json.loads((ROOT/'mock_integrations/energy_events.json').read_text(encoding='utf-8'))[0]
    before = replay.state()[1]
    require(len(before) == size, 'Incorrect facility count')
    require(sum(r['snapshot']['readiness']=='ready' for r in before)==size//10, 'Incorrect initial readiness')
    changed = replay.initial_energy(event)
    require(changed['snapshot']['snapshot_version']==2 and changed['notify']==['H3','H5'], 'Energy transition failed')
    repeated = replay.initial_energy(event)
    require(not repeated['notify'] and repeated['snapshot']==changed['snapshot'], 'Duplicate event changed state')
    replay.start()
    timings, checks, intents = [], 0, 1
    initial_resources = {r['facility_id']:r['snapshot']['resources'] for r in before}
    for minute in range(1,12):
        t[0] = minute
        a = perf_counter()
        reports, done = replay.tick()
        timings.append((perf_counter()-a)*1000)
        checks += len(reports)
        intents += sum(bool(r['notify']) for r in reports)
        require(done == (minute==11), 'Wrong completion state')
        require(all(not r['delivered'] and r['simulated'] for r in reports), 'Nonlocal notification')
        require(all(r['snapshot']['resources']==initial_resources[r['facility_id']] for r in reports), 'Confirmed resources modified')
        if minute==10:
            require(len(reports)==size, 'Expiry did not cover every facility')
            require(all(r['risk']['current_occupancy'] is None and r['snapshot']['readiness']=='uncertain' and r['notify']==['H3','H5'] for r in reports), 'Expiry did not fail closed')
    now, final = replay.state()
    require(now==CLOCK+timedelta(minutes=11), 'Wrong final clock')
    require(all(r['snapshot']['snapshot_version']==(3 if r['facility_id']=='FAC-DEMO-01' else 2) for r in final), 'Wrong final versions')
    require(intents==size+1, 'Unexpected notification count')
    require(replay.tick()==([],True), 'Completed replay mutated')
    return dict(facilities=size, checks=checks, intents=intents, init_ms=round(init_ms,3),
                median_tick_ms=round(sorted(timings)[len(timings)//2],3),
                p95_tick_ms=round(sorted(timings)[math.ceil(.95*len(timings))-1],3),
                max_tick_ms=round(max(timings),3))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sizes', nargs='+', type=int, default=[10,100,500])
    args=p.parse_args()
    for size in args.sizes:
        print(json.dumps(benchmark(size),sort_keys=True),flush=True)
    print('H2 SYNTHETIC STRESS VERIFIED | No persistence | No external sending',flush=True)


if __name__=='__main__':
    main()
