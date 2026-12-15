"""Deterministic local adaptive monitoring and notification intents.

No wall-clock scheduler, transport, database writes or capacity allocation.
Replay uses an explicit clock; call poll periodically from a future worker.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping

from backend.agents.h2_energy import EnergyMonitor
from backend.agents.h2_risk import AnomalySignal, ForecastSignal, assess_risk
from backend.schemas.internal import HospitalInput, HospitalSnapshot

DEFAULT_INTERVALS = {'low':300, 'indeterminate':120, 'elevated':120, 'high':60, 'critical':30}


def aware(now):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('Aware clock required')
    return now


def next_check(s, risk, intervals=DEFAULT_INTERVALS):
    now = s.test_clock
    candidates = [now + timedelta(seconds=intervals[risk['risk_level']])]
    # Wake at a freshness boundary, including the start of future evidence.
    for e in [s.power, *s.resources, *s.services]:
        candidates.extend(t for t in (e.observed_at, e.valid_until) if t > now)
    for k, end in [('forecast','target_at'), ('anomaly','observed_at')]:
        signal = risk.get(k)
        if signal:
            t = datetime.fromisoformat(signal[end].replace('Z','+00:00'))
            if k == 'anomaly': t += timedelta(hours=1)
            if t > now: candidates.append(t)
    return min(candidates)


def _sem(s):
    return s.model_dump(exclude={'test_clock','snapshot_version'})


def _signature(r):
    return (r['risk_level'], tuple(sorted(r['reasons'])), tuple(sorted(r['missing_evidence'])))


@dataclass
class _State:
    energy: EnergyMonitor
    snapshot: HospitalSnapshot
    forecast: ForecastSignal | None
    anomaly: AnomalySignal | None
    risk: dict
    due: datetime
    source_gates: tuple[str, ...]


class AdaptiveMonitor:
    """Single-threaded local replay. All returned reports are detached copies.

    Retains negative source readiness gates; a power event cannot clear them.
    New source observations require explicit reinitialization in this stage.
    Notifications are local intents for H3/H5, not actual deliveries.
    """
    def __init__(self, snapshots, *, forecasts=None, anomalies=None, intervals:Mapping[str,int]|None=None):
        self.intervals = dict(DEFAULT_INTERVALS if intervals is None else intervals)
        if set(self.intervals) != set(DEFAULT_INTERVALS) or any(type(v) is not int or v <= 0 for v in self.intervals.values()):
            raise ValueError('Invalid monitoring intervals')
        items = [HospitalSnapshot.model_validate(s.model_dump()) for s in snapshots]
        if not items or len({s.facility_id for s in items}) != len(items):
            raise ValueError('Empty or duplicate facilities')
        if len({s.test_clock for s in items}) != 1:
            raise ValueError('Snapshots must share one clock')
        self._clock = items[0].test_clock
        self._states = {}
        forecasts, anomalies = forecasts or {}, anomalies or {}
        if (set(forecasts) | set(anomalies)) - {s.facility_id for s in items}:
            raise ValueError('Unknown signal facility')
        for s in items:
            f = ForecastSignal.model_validate(forecasts[s.facility_id]) if forecasts.get(s.facility_id) is not None else None
            a = AnomalySignal.model_validate(anomalies[s.facility_id]) if anomalies.get(s.facility_id) is not None else None
            r = assess_risk(s, f, a)
            energy = EnergyMonitor(HospitalInput.model_validate(s.model_dump(include=set(HospitalInput.model_fields))))
            gates = tuple(x for x in s.alerts if x in ('SOURCE_FACILITY_UNAVAILABLE','SOURCE_FACILITY_UNCERTAIN'))
            self._states[s.facility_id] = _State(energy,s,f,a,r,next_check(s,r,self.intervals),gates)

    def _time(self, now):
        aware(now)
        if now < self._clock: raise ValueError('Clock cannot move backwards')

    @staticmethod
    def _view(st, trigger, notify=(), event_status=None):
        return dict(facility_id=st.snapshot.facility_id, snapshot=st.snapshot.model_dump(mode='json'),
                    risk=deepcopy(st.risk), next_check=st.due.isoformat(), trigger=trigger,
                    event_status=event_status, notify=list(notify), delivered=False, simulated=True)

    def initial_reports(self):
        return [self._view(st,'initial') for _,st in sorted(self._states.items())]

    def _advance(self, fid, now, trigger, message=None):
        old = self._states[fid]
        # Work on a copy so invalid messages cannot partially update state.
        energy = deepcopy(old.energy)
        result = energy.tick(now) if message is None else energy.apply(message,now)
        s = result.snapshot
        for gate in old.source_gates:
            if gate not in s.alerts: s.alerts.append(gate)
        if 'SOURCE_FACILITY_UNAVAILABLE' in old.source_gates and s.power.fresh(now):
            s.readiness = 'unavailable'
        elif old.source_gates and s.readiness == 'ready':
            s.readiness = 'uncertain'
        changed = _sem(s) != _sem(old.snapshot)
        s.snapshot_version = old.snapshot.snapshot_version + int(changed)
        s = HospitalSnapshot.model_validate(s.model_dump())
        risk = assess_risk(s,old.forecast,old.anomaly)
        notify = ('H3','H5') if changed or _signature(risk) != _signature(old.risk) else ()
        st = _State(energy,s,old.forecast,old.anomaly,risk,next_check(s,risk,self.intervals),old.source_gates)
        # Replay/duplicate checks must not postpone an already scheduled check.
        if trigger == 'energy' and not changed and not notify and old.due > now:
            st.due = min(old.due,st.due)
        self._states[fid] = st
        return self._view(st,trigger,notify,result.status if message is not None else None)

    def poll(self, now):
        self._time(now)
        reports = [self._advance(fid,now,'periodic') for fid,st in sorted(self._states.items()) if st.due <= now]
        self._clock = now
        return reports

    def apply_energy(self, message, now):
        self._time(now)
        fid = message.get('payload',{}).get('facility_id')
        if fid not in self._states: raise ValueError('Unknown facility')
        report = self._advance(fid,now,'energy',message)
        self._clock = now
        return report
