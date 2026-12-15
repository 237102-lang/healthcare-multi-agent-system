"""Standalone loopback H2 review. Fixed-clock synthetic demo; no external sends."""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from threading import RLock
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h2_sources import from_csv, demo_services
from backend.agents.h3_recommendation import select_candidates
from backend.schemas.internal import CandidateInput, PreparationInput, approval_gate

ROOT = Path(__file__).resolve().parents[1]
CLOCK = datetime.fromisoformat('2026-12-05T10:42:00+02:00')
ISSUE = '2026-12-05T08:00:00+00:00'


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['reset', 'power_event', 'advance_minute', 'expire_evidence']


class Review:
    def __init__(self, snapshots, forecasts, anomalies, root=ROOT):
        self._initial = deepcopy((snapshots, forecasts, anomalies))
        self._h3 = read_json(root/'contracts/examples/h3_candidate_input.json')
        self._h5 = read_json(root/'contracts/examples/h5_input.json')
        self._energy = read_json(root/'mock_integrations/energy_events.json')[0]
        self._lock = RLock()
        self._worker = self._new_worker()
        self._now = CLOCK
        self._last = self._worker.initial_reports()

    def _new_worker(self):
        s, f, a = deepcopy(self._initial)
        return AdaptiveMonitor(s, forecasts=f, anomalies=a)

    def _report(self, worker, now, last):
        reports = worker.initial_reports()
        snapshots = [r['snapshot'] for r in reports]
        h3 = CandidateInput.model_validate(dict(self._h3, snapshots=snapshots, now=now))
        candidates = select_candidates(h3).model_dump(mode='json')
        snap = next(s for s in snapshots if s['facility_id'] == self._h5['plan']['facility_id'])
        h5 = PreparationInput.model_validate(dict(self._h5, current_snapshot=snap, now=now))
        return dict(clock=now.isoformat(), simulated=True, external_sending=False,
                    persisted=False, hospitals=reports, last_actions=deepcopy(last),
                    h3_candidates=candidates, h5_fixture_gate=approval_gate(h5),
                    h5_mode='shared approval gate with fixture, not H5 agent',
                    scheduler_mode='manual virtual clock')

    def state(self):
        with self._lock:
            return self._report(self._worker, self._now, self._last)

    def apply(self, action):
        with self._lock:
            now = self._now
            worker = deepcopy(self._worker)
            if action == 'reset':
                now = CLOCK
                worker = self._new_worker()
                last = worker.initial_reports()
            elif action == 'power_event':
                last = [worker.apply_energy(deepcopy(self._energy), now)]
            elif action in ('advance_minute', 'expire_evidence'):
                now = now + timedelta(minutes=1) if action == 'advance_minute' else max(now, CLOCK+timedelta(minutes=10))
                if now > CLOCK + timedelta(hours=1):
                    raise ValueError('Replay limited to one hour; reset to continue')
                last = worker.poll(now)
            else:
                raise ValueError('Unknown action')
            result = self._report(worker, now, last)
            self._worker, self._now, self._last = worker, now, last
            return result


def create_app(review):
    app = FastAPI(title='H2 local simulation review')

    @app.get('/', response_class=HTMLResponse)
    def page():
        return (ROOT/'backend/h2_review_local.html').read_text(encoding='utf-8')

    @app.get('/h2/review/state')
    def state():
        return review.state()

    @app.post('/h2/review/action')
    def action(data: Action):
        try:
            return review.apply(data.action)
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

    return app


def main():
    import pandas as pd
    import uvicorn
    from backend.agents.h2_forecasting import forecast_latest
    from backend.agents.h2_anomaly import detect_latest
    from backend.h2_risk_local import load_local_bundle
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--forecast-dir', required=True, type=Path)
    p.add_argument('--anomaly-dir', required=True, type=Path)
    p.add_argument('--port', type=int, default=8012)
    args = p.parse_args()
    snapshots = from_csv(now=CLOCK, services=demo_services())
    raw = pd.read_csv(ROOT/'datasets/hospital_history.csv')
    f = load_local_bundle(args.forecast_dir, 'h2_forecast.joblib')
    a = load_local_bundle(args.anomaly_dir, 'h2_anomaly.joblib')
    issue = pd.Timestamp(ISSUE)
    review = Review(snapshots,
        {r['facility_id']:r for r in forecast_latest(raw,f,issue)},
        {r['facility_id']:r for r in detect_latest(raw,a,issue)})
    uvicorn.run(create_app(review), host='127.0.0.1', port=args.port)


if __name__ == '__main__':
    main()
