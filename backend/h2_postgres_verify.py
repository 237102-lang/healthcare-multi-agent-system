"""Opt-in PostgreSQL integration check in an isolated, uniquely named schema.

Creates regular tables (not TEMP), checks across independent connections, and
removes only the schema created by this invocation unless --keep is selected.
The original hospital tables are read only. No notification is delivered.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
import re
from threading import Barrier
from uuid import uuid4

from sqlalchemy import create_engine, text, select, func
from backend.agents.h2_sources import from_db, demo_services
from backend.agents.h2_store import SnapshotStore, history

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_RE = re.compile(r'h2_verify_[0-9a-f]{16}\Z')


def schema_name():
    return 'h2_verify_' + uuid4().hex[:16]


def quote_schema(name):
    if not SCHEMA_RE.fullmatch(name):
        raise ValueError('Not an H2 verification schema')
    return '"' + name + '"'


def migration_statement():
    sql = (ROOT / 'migrations/002_h2_snapshot_history.sql').read_text(encoding='utf-8')
    statements = [s.strip() for s in sql.split(';') if s.strip()]
    # Run the existing migration's CREATE inside our own transaction. Never
    # execute arbitrary other migration statements in this verification tool.
    create = [s for s in statements if s.startswith('CREATE TABLE IF NOT EXISTS h2_snapshot_history (')]
    if len(create) != 1 or len(statements) != 3 or statements[-1] != 'COMMIT':
        raise RuntimeError('Unexpected migration structure; stop and review')
    return create[0]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def race(engine, snapshots, workers=4):
    barrier = Barrier(workers, timeout=15)
    def write():
        barrier.wait()
        return SnapshotStore(engine).save_many(snapshots)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(write) for _ in range(workers)]
        return [r for f in futures for r in f.result(timeout=90)]


def run(base, now, *, keep=False):
    if base.dialect.name != 'postgresql' or now.utcoffset() is None:
        raise ValueError('PostgreSQL and timezone-aware replay clock required')
    services = demo_services()
    initial = from_db(base, now=now, services=services)
    expired = from_db(base, now=now + timedelta(minutes=10), services=services)
    require(len(initial) == 10, 'Expected ten synthetic facilities')
    require([s.facility_id for s in initial] == [s.facility_id for s in expired], 'Source directory changed during verification')
    require(all(s.readiness == 'uncertain' for s in expired), 'Replay expiry assumptions do not match source data')
    name = schema_name()
    ident = quote_schema(name)
    isolated = None
    created = False
    success = False
    try:
        with base.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {ident}'))
        created = True
        print('Isolated schema:', name, flush=True)
        def connect():
            return create_engine(base.url, pool_pre_ping=True, pool_size=4, max_overflow=0,
                                 connect_args={'options': f'-c search_path={name} -c lock_timeout=10000 -c statement_timeout=30000'})
        isolated = connect()
        with isolated.begin() as conn:
            require(conn.scalar(text('SELECT current_schema()')) == name, 'Isolation failed')
            conn.execute(text('CREATE TABLE hospitals (facility_id text PRIMARY KEY)'))
            conn.execute(text('INSERT INTO hospitals (facility_id) VALUES (:fid)'), [{'fid': s.facility_id} for s in initial])
            conn.execute(text(migration_statement()))
        first = race(isolated, initial)
        require(len(first) == 40 and sum(r.changed for r in first) == 10, 'Concurrent first write duplicated a version')
        require(all(r.snapshot.snapshot_version == 1 for r in first), 'Unexpected first version')
        print('PASS: 4 concurrent writers, exactly 10 initial versions', flush=True)
        isolated.dispose()
        isolated = connect()
        store = SnapshotStore(isolated)
        for s in initial:
            require(store.current(s.facility_id) == s, 'Snapshot did not survive reconnection')
        print('PASS: 10 snapshots survived new engine and connections', flush=True)
        second = race(isolated, expired)
        require(len(second) == 40 and sum(r.changed for r in second) == 10, 'Concurrent change duplicated a version')
        require(all(r.snapshot.snapshot_version == 2 for r in second), 'Unexpected changed version')
        print('PASS: 4 concurrent writers, exactly 10 new versions', flush=True)
        later = expired[0].model_copy(deep=True)
        later.test_clock += timedelta(seconds=1)
        later.alerts.append('H2_VERIFY_ROLLBACK')
        unknown = later.model_copy(update={'facility_id': 'ZZZ-H2-VERIFY-UNKNOWN'})
        try:
            store.save_many([later, unknown])
        except ValueError as exc:
            require('Unknown facility' in str(exc), 'Unexpected rollback error')
        else:
            raise AssertionError('Unknown facility was accepted')
        require(store.current(later.facility_id).snapshot_version == 2, 'Atomic rollback failed')
        require('H2_VERIFY_ROLLBACK' not in store.current(later.facility_id).alerts, 'Partial update was committed')
        print('PASS: atomic rollback on unknown facility', flush=True)
        try:
            store.save_many(initial)
        except ValueError as exc:
            require('clock regressed' in str(exc), 'Unexpected stale-write error')
        else:
            raise AssertionError('Clock regression accepted')
        with isolated.connect() as conn:
            count = conn.scalar(select(func.count()).select_from(history))
        require(count == 20, 'Expected exactly 20 persisted history rows')
        print('PASS: stale writes rejected; exactly 20 history rows', flush=True)
        success = True
    finally:
        if isolated is not None:
            isolated.dispose()
        if created and not (keep and success):
            with base.begin() as conn:
                conn.execute(text(f'DROP SCHEMA {ident} CASCADE'))
            print('Cleaned up isolated schema:', name, flush=True)
        elif created:
            print('Retained isolated schema:', name, flush=True)
    print('POSTGRESQL PERSISTENCE AND CONCURRENCY VERIFIED', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clock', required=True, type=datetime.fromisoformat)
    parser.add_argument('--keep', action='store_true', help='Retain the new isolated schema on success')
    args = parser.parse_args()
    from backend.database import engine
    try:
        run(engine, args.clock, keep=args.keep)
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
