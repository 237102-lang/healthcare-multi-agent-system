"""Bounded wall-clock-driven synthetic replay, with no writes or external sends."""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
from threading import Event, RLock
from time import monotonic

from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.h2_review_local import CLOCK, ISSUE, ROOT, read_json


class ScheduledReplay:
    """Serialize ticks and commit only successful monitor operations.

    Monotonic elapsed time drives a bounded historical simulation. Not a live
    evidence ingestion service: source observations and ML signals are fixed.
    """
    def __init__(self, worker, *, start, speed=60, minutes=11, timer=monotonic):
        if start.utcoffset() is None or not isfinite(speed) or not 0 < speed <= 600:
            raise ValueError('Aware clock and speed in (0, 600] required')
        if not isfinite(minutes) or not 0 < minutes <= 60:
            raise ValueError('Replay duration must be in (0, 60] minutes')
        initial = worker.initial_reports()
        if any(datetime.fromisoformat(r['snapshot']['test_clock']) != start for r in initial):
            raise ValueError('Worker clock must match replay start')
        self._worker = deepcopy(worker)
        self._start = start
        self._end = start + timedelta(minutes=minutes)
        self._now = start
        self._speed = speed
        self._timer = timer
        self._anchor = None
        self._lock = RLock()

    def start(self):
        with self._lock:
            if self._anchor is not None:
                raise RuntimeError('Replay already started')
            self._anchor = self._timer()

    def initial_energy(self, message):
        with self._lock:
            if self._anchor is not None:
                raise RuntimeError('Initial event must precede scheduler start')
            candidate = deepcopy(self._worker)
            report = candidate.apply_energy(message, self._now)
            self._worker = candidate
            return report

    def state(self):
        with self._lock:
            return self._now, self._worker.initial_reports()

    def tick(self):
        with self._lock:
            if self._anchor is None:
                raise RuntimeError('Replay not started')
            elapsed = max(0, self._timer() - self._anchor)
            # Clamp before constructing a timedelta, including long suspensions.
            seconds = min(elapsed * self._speed, (self._end-self._start).total_seconds())
            now = max(self._now, self._start + timedelta(seconds=seconds))
            if now == self._now:
                return [], now == self._end
            candidate = deepcopy(self._worker)
            reports = candidate.poll(now)
            self._worker, self._now = candidate, now
            return reports, now == self._end


def run_scheduled(replay, emit, *, interval=.25, timeout=90):
    """Actual APScheduler 3.x driver. Always shuts down on failure or timeout."""
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.events import EVENT_JOB_ERROR
    if not isfinite(interval) or interval <= 0 or not isfinite(timeout) or timeout <= 0:
        raise ValueError('Positive interval and timeout required')
    done, errors = Event(), []
    scheduler = BackgroundScheduler(timezone='UTC')

    def task():
        if done.is_set():
            return
        reports, finished = replay.tick()
        for report in reports:
            emit(report)
        if finished:
            done.set()

    def failed(event):
        errors.append(event.exception)
        done.set()

    scheduler.add_listener(failed, EVENT_JOB_ERROR)
    scheduler.add_job(task, 'interval', seconds=interval, id='h2-replay',
                      max_instances=1, coalesce=True, misfire_grace_time=5)
    replay.start()
    scheduler.start()
    try:
        if not done.wait(timeout):
            raise TimeoutError('Scheduled replay did not finish within its local time limit')
    finally:
        scheduler.shutdown(wait=True)
    if errors:
        raise RuntimeError('Scheduled replay failed') from errors[0]


def main():
    import pandas as pd
    from backend.agents.h2_sources import from_csv, demo_services
    from backend.agents.h2_forecasting import forecast_latest
    from backend.agents.h2_anomaly import detect_latest
    from backend.h2_risk_local import load_local_bundle

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--forecast-dir', required=True, type=Path)
    p.add_argument('--anomaly-dir', required=True, type=Path)
    p.add_argument('--speed', type=float, default=60)
    p.add_argument('--minutes', type=float, default=11)
    p.add_argument('--power-event', action='store_true')
    args = p.parse_args()
    snapshots = from_csv(now=CLOCK, services=demo_services())
    raw = pd.read_csv(ROOT/'datasets/hospital_history.csv')
    f = load_local_bundle(args.forecast_dir, 'h2_forecast.joblib')
    a = load_local_bundle(args.anomaly_dir, 'h2_anomaly.joblib')
    issue = pd.Timestamp(ISSUE)
    monitor = AdaptiveMonitor(snapshots,
        forecasts={r['facility_id']:r for r in forecast_latest(raw,f,issue)},
        anomalies={r['facility_id']:r for r in detect_latest(raw,a,issue)})
    replay = ScheduledReplay(monitor, start=CLOCK, speed=args.speed, minutes=args.minutes)
    counts = {'checks':0, 'notifications':0}

    def show(r):
        print(r['snapshot']['test_clock'], r['facility_id'], r['trigger'],
              r['snapshot']['readiness'], r['risk']['risk_level'],
              'v'+str(r['snapshot']['snapshot_version']),
              'notify='+(','.join(r['notify']) or '-'), flush=True)
        counts['checks'] += int(r['trigger']=='periodic')
        counts['notifications'] += bool(r['notify'])

    print('INITIAL', flush=True)
    for r in replay.state()[1]: show(r)
    if args.power_event:
        print('INITIAL POWER EVENT', flush=True)
        show(replay.initial_energy(read_json(ROOT/'mock_integrations/energy_events.json')[0]))
    print('APScheduler started | historical simulation | no database writes', flush=True)
    run_scheduled(replay, show, timeout=args.minutes*60/args.speed+30)
    now, reports = replay.state()
    print('Final simulation clock:', now.isoformat())
    print('Facilities:',len(reports),'| Periodic checks:',counts['checks'],
          '| Local notification intents:',counts['notifications'])
    print('SCHEDULER REPLAY COMPLETED | No external sending | No persistence')


if __name__ == '__main__':
    main()
