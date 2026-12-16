"""Versioned local snapshots. PostgreSQL row locks serialize per-facility writes.

Run the explicit migration first. This module never creates or changes source
 tables. History records the first evaluation of each version; last_checked_at
 tracks repeated checks without invalidating unchanged plans.
"""
from dataclasses import dataclass
from datetime import datetime
from sqlalchemy import Table, Column, MetaData, String, Integer, JSON, select, insert, update
from backend.schemas.internal import HospitalSnapshot

metadata = MetaData()
hospitals = Table('hospitals', metadata, Column('facility_id', String, primary_key=True))
history = Table('h2_snapshot_history', metadata,
    Column('facility_id', String, primary_key=True),
    Column('snapshot_version', Integer, primary_key=True),
    Column('snapshot', JSON, nullable=False),
    Column('last_checked_at', String, nullable=False))


@dataclass(frozen=True)
class StoredSnapshot:
    snapshot: HospitalSnapshot
    changed: bool
    notify: tuple[str, ...]


def _semantic(s):
    return s.model_dump(mode='json', exclude={'test_clock', 'snapshot_version'})


def _reject_regression(old, new):
    if new.power.observed_at < old.power.observed_at:
        raise ValueError('Power evidence regressed')
    for field, key in [('resources','resource_type'), ('services','care_need')]:
        times = {getattr(x,key):x.observed_at for x in getattr(old,field)}
        if any(x.observed_at < times[getattr(x,key)] for x in getattr(new,field) if getattr(x,key) in times):
            raise ValueError(f'{field} evidence regressed')


class SnapshotStore:
    def __init__(self, engine):
        if engine.dialect.name not in ('postgresql','sqlite'):
            raise ValueError('Unsupported snapshot database')
        self.engine = engine

    @staticmethod
    def _latest(conn, fid):
        return conn.execute(select(history).where(history.c.facility_id==fid)
            .order_by(history.c.snapshot_version.desc()).limit(1)).mappings().first()

    def save_many(self, snapshots):
        items = [HospitalSnapshot.model_validate(s.model_dump()) for s in snapshots]
        if len({s.facility_id for s in items}) != len(items):
            raise ValueError('Duplicate facility in batch')
        results = []
        with self.engine.begin() as conn:
            for s in sorted(items, key=lambda x:x.facility_id):
                # Lock an existing directory row even for the first version.
                # SQLite is supported only for isolated sequential tests.
                fid = s.facility_id
                lock = select(hospitals.c.facility_id).where(hospitals.c.facility_id==fid).with_for_update()
                if conn.execute(lock).scalar_one_or_none() is None:
                    raise ValueError(f'Unknown facility: {fid}')
                latest = self._latest(conn, fid)
                if latest:
                    old = HospitalSnapshot.model_validate(latest['snapshot'])
                    if s.test_clock < datetime.fromisoformat(latest['last_checked_at']):
                        raise ValueError('Snapshot clock regressed')
                    _reject_regression(old,s)
                    changed = _semantic(s) != _semantic(old)
                    version = old.snapshot_version + int(changed)
                else:
                    version, changed = 1, True
                s.snapshot_version = version
                clock = s.test_clock.isoformat()
                if changed:
                    conn.execute(insert(history).values(facility_id=fid, snapshot_version=version,
                        snapshot=s.model_dump(mode='json'), last_checked_at=clock))
                else:
                    conn.execute(update(history).where(history.c.facility_id==fid, history.c.snapshot_version==version)
                        .values(last_checked_at=clock))
                results.append(StoredSnapshot(s, changed, ('H3','H5') if changed else ()))
        return results

    def current(self, facility_id):
        with self.engine.connect() as conn:
            row = self._latest(conn, facility_id)
            if row is None:
                return None
            payload = dict(row['snapshot'])
            payload['test_clock'] = row['last_checked_at']
            return HospitalSnapshot.model_validate(payload)
