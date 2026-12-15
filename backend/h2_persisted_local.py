"""Scheduled H2 replay with durable snapshots in an isolated PostgreSQL schema.

Reads original synthetic data once. Never sends messages, edits source rows, or
starts a real incident. The shared reader can also be used with a migrated DB.
"""
import argparse
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, func, select, text
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h2_sources import from_db, demo_services
from backend.agents.h2_store import SnapshotStore, history
from backend.agents.h3_recommendation import select_candidates
from backend.h2_postgres_verify import schema_name, quote_schema, migration_statement
from backend.h2_review_local import CLOCK, ISSUE, ROOT, read_json
from backend.h2_scheduler_local import ScheduledReplay, run_scheduled
from backend.schemas.internal import HospitalSnapshot, CandidateInput, PreparationInput, approval_gate


def read_current(engine, facility_ids):
    """Read all requested latest persisted snapshots in a single SQL statement.

    Fail closed if any facility is missing. Consumers still check evidence
    freshness at their own decision clock; a stored snapshot is not a reservation.
    """
    ids = tuple(facility_ids)
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('Nonempty unique facility IDs required')
    ranked = select(history, func.row_number().over(
        partition_by=history.c.facility_id,
        order_by=history.c.snapshot_version.desc()).label('rn')
        ).where(history.c.facility_id.in_(ids)).subquery()
    with engine.connect() as conn:
        rows = conn.execute(select(ranked).where(ranked.c.rn == 1)
                            .order_by(ranked.c.facility_id)).mappings().all()
    if {r['facility_id'] for r in rows} != set(ids):
        raise ValueError('Missing persisted facility snapshot')
    result = []
    for r in rows:
        s = HospitalSnapshot.model_validate(dict(r['snapshot'], test_clock=r['last_checked_at']))
        if s.facility_id != r['facility_id'] or s.snapshot_version != r['snapshot_version']:
            raise ValueError('Stored snapshot identity mismatch')
        result.append(s)
    return result


class PersistedReplay(ScheduledReplay):
    """Single writer, new empty history; commit each batch before reporting it.

    Roll back the in-memory cursor on failed writes. No restart/resume or
    durable delivery guarantee; use a fresh isolated history for each replay.
    """
    def __init__(self, worker, store, **kwargs):
        super().__init__(worker, **kwargs)
        self.store = store
        with store.engine.connect() as conn:
            if conn.scalar(select(func.count()).select_from(history)):
                raise ValueError('Replay requires empty isolated history')
        self._initial = self._persist(super().state()[1])

    def _persist(self, reports):
        if not reports:
            return []
        snapshots = [HospitalSnapshot.model_validate(r['snapshot']) for r in reports]
        stored = {r.snapshot.facility_id:r for r in self.store.save_many(snapshots)}
        result = deepcopy(reports)
        for r in result:
            s = stored[r['facility_id']]
            # DB versions are authoritative. Single-writer empty history keeps
            # the replay's version sequence aligned with the store.
            r['snapshot'] = s.snapshot.model_dump(mode='json')
            r['persisted'] = True
            r['version_changed'] = s.changed
            r['notify'] = sorted(set(r['notify']) | (set(s.notify) if r['trigger'] != 'initial' else set()))
        return result

    def initial_reports(self):
        return deepcopy(self._initial)

    def initial_energy(self, message):
        with self._lock:
            before = self._worker
            try:
                return self._persist([super().initial_energy(message)])[0]
            except Exception:
                self._worker = before
                raise

    def tick(self):
        with self._lock:
            before, now = self._worker, self._now
            try:
                reports, done = super().tick()
                return self._persist(reports), done
            except Exception:
                self._worker, self._now = before, now
                raise


def consumer_view(engine, ids, now, root=ROOT):
    """Use persisted data, not monitor memory, with real H3 and H5 fixture gate."""
    snapshots = read_current(engine, ids)
    if any(s.test_clock > now for s in snapshots):
        raise ValueError('Consumer clock precedes persisted evidence check')
    h3 = read_json(root/'contracts/examples/h3_candidate_input.json')
    h5 = read_json(root/'contracts/examples/h5_input.json')
    candidates = select_candidates(CandidateInput.model_validate(dict(h3, snapshots=snapshots, now=now)))
    snap = next(s for s in snapshots if s.facility_id == h5['plan']['facility_id'])
    gate = approval_gate(PreparationInput.model_validate(dict(h5, current_snapshot=snap, now=now)))
    return len(candidates.candidates), gate


def run(base, args):
    if base.dialect.name != 'postgresql':
        raise ValueError('PostgreSQL required for isolated replay')
    import pandas as pd
    from backend.agents.h2_forecasting import forecast_latest
    from backend.agents.h2_anomaly import detect_latest
    from backend.h2_risk_local import load_local_bundle
    snapshots = from_db(base, now=CLOCK, services=demo_services())
    ids = [s.facility_id for s in snapshots]
    raw = pd.read_csv(ROOT/'datasets/hospital_history.csv')
    f = load_local_bundle(args.forecast_dir, 'h2_forecast.joblib')
    a = load_local_bundle(args.anomaly_dir, 'h2_anomaly.joblib')
    issue = pd.Timestamp(ISSUE)
    worker = AdaptiveMonitor(snapshots,
        forecasts={r['facility_id']:r for r in forecast_latest(raw,f,issue)},
        anomalies={r['facility_id']:r for r in detect_latest(raw,a,issue)})
    name = schema_name()
    ident = quote_schema(name)
    isolated = None
    created = False
    try:
        with base.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {ident}'))
        created = True
        print('Isolated schema:', name, flush=True)
        def connect():
            return create_engine(base.url, pool_pre_ping=True,
                connect_args={'options': f'-c search_path={name} -c lock_timeout=10000 -c statement_timeout=30000'})
        isolated = connect()
        with isolated.begin() as conn:
            if conn.scalar(text('SELECT current_schema()')) != name:
                raise RuntimeError('Isolation failed')
            conn.execute(text('CREATE TABLE hospitals (facility_id text PRIMARY KEY)'))
            conn.execute(text('INSERT INTO hospitals VALUES (:fid)'), [{'fid':fid} for fid in ids])
            conn.execute(text(migration_statement()))
        replay = PersistedReplay(worker, SnapshotStore(isolated), start=CLOCK, speed=args.speed, minutes=11)
        def check(label, expected):
            # Independent engine/connection: verify committed state, not memory.
            reader = connect()
            try:
                n, gate = consumer_view(reader, ids, replay.state()[0])
                print(f'{label}: H3 eligible={n} | H5 fixture gate={"PASS" if gate else "BLOCKED"}', flush=True)
                if n != expected:
                    raise AssertionError('Unexpected H3 eligibility')
                return gate
            finally:
                reader.dispose()
        initial_gate = check('INITIAL PERSISTED', 1)
        event = read_json(ROOT/'mock_integrations/energy_events.json')[0]
        r = replay.initial_energy(event)
        if not r['version_changed'] or r['snapshot']['snapshot_version'] != 2:
            raise AssertionError('Power event did not create version 2')
        print('POWER PERSISTED:', r['facility_id'], 'v2', 'notify='+','.join(r['notify']), flush=True)
        blocked_gate = check('AFTER POWER PERSISTED', 0)
        if initial_gate is not True or blocked_gate is not False:
            raise AssertionError('Fixture gate did not change')
        if replay.initial_energy(event)['version_changed']:
            raise AssertionError('Duplicate event created a version')
        counts = {'checks':0, 'changed':0, 'intents':0}
        def show(r):
            counts['checks'] += 1
            counts['changed'] += r['version_changed']
            counts['intents'] += bool(r['notify'])
            if r['version_changed']:
                print('PERIODIC PERSISTED:', r['facility_id'], 'v'+str(r['snapshot']['snapshot_version']), flush=True)
        run_scheduled(replay, show, timeout=660/args.speed+30)
        final_gate = check('FINAL PERSISTED', 0)
        reader = connect()
        try:
            final = read_current(reader, ids)
            with reader.connect() as conn:
                rows = conn.scalar(select(func.count()).select_from(history))
            if len(final) != 10 or rows != 21 or counts['changed'] != 10:
                raise AssertionError('Unexpected history/version counts')
            if final_gate is not False or any(s.readiness != 'uncertain' for s in final):
                raise AssertionError('Expiry failed to block fixture')
            print('History rows:', rows, '| Periodic checks:', counts['checks'], '| Periodic notification intents:', counts['intents'], flush=True)
        finally:
            reader.dispose()
    finally:
        if isolated is not None:
            isolated.dispose()
        if created:
            with base.begin() as conn:
                conn.execute(text(f'DROP SCHEMA {ident} CASCADE'))
            print('Cleaned up isolated schema:', name, flush=True)
    print('H2 SCHEDULED PERSISTENCE VERIFIED | No external sending | Isolated replay', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--forecast-dir', required=True, type=Path)
    p.add_argument('--anomaly-dir', required=True, type=Path)
    p.add_argument('--speed', type=float, default=60)
    args = p.parse_args()
    from backend.database import engine
    try:
        run(engine,args)
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
