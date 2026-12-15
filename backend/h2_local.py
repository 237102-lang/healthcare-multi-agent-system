"""Explicit CLI for read-only evidence or opt-in snapshot persistence."""
import argparse
from backend.agents.h2_sources import from_csv, from_db, demo_services
from backend.agents.h2_store import SnapshotStore


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', choices=['csv','db'], default='csv')
    p.add_argument('--clock', required=True, help='Explicit timezone-aware simulation clock')
    p.add_argument('--demo-services', action='store_true', help='Use supplied explicit service evidence for FAC-DEMO-01 only')
    p.add_argument('--persist', action='store_true', help='Write snapshots only; migration must already exist')
    a = p.parse_args()
    if a.persist and a.source != 'db':
        p.error('--persist requires --source db')
    opts = dict(now=a.clock, services=demo_services() if a.demo_services else {})
    if a.source == 'db':
        from backend.database import engine
        snapshots = from_db(engine, **opts)
        if a.persist:
            snapshots = [r.snapshot for r in SnapshotStore(engine).save_many(snapshots)]
    else:
        snapshots = from_csv(**opts)
    for s in snapshots:
        print(s.facility_id, 'v'+str(s.snapshot_version), s.readiness, ','.join(s.alerts) or '-')
    print('Facilities:', len(snapshots), '| Persisted:', a.persist)


if __name__ == '__main__':
    main()
