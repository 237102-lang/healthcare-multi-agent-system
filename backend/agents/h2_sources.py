"""Read-only local H2 evidence adapters. No inferred service availability."""
from collections import defaultdict
from csv import DictReader
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text
from backend.agents.h2_monitoring import monitor
from backend.schemas.internal import HospitalInput, HospitalSnapshot, Service

ROOT = Path(__file__).resolve().parents[2]
TABLES = ('hospitals', 'hospital_resources', 'hospital_status')
RESOURCE_TTL_MINUTES = 10  # proposed local policy, matches h2_input example


def _time(value):
    result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.utcoffset() is None:
        raise ValueError('Aware observation time required')
    return result


def _index(rows, key):
    result = {}
    for row in rows:
        ident = row[key]
        if ident in result:
            raise ValueError(f'Duplicate {key}: {ident}')
        result[ident] = row
    return result


def demo_services(root=ROOT):
    """Explicit opt-in, not a claim of readiness of every facility."""
    fixture = HospitalInput.model_validate_json((Path(root)/'contracts/examples/h2_input.json').read_text(encoding='utf-8'))
    return {fixture.facility_id: fixture.services}


def build_snapshots(hospitals, resources, statuses, *, now, services=None, ttl_minutes=RESOURCE_TTL_MINUTES):
    now = _time(now)
    if type(ttl_minutes) is not int or ttl_minutes <= 0:
        raise ValueError('Positive integer resource TTL required')
    directory = _index(hospitals, 'facility_id')
    states = _index(statuses, 'facility_id')
    services = services or {}
    grouped = defaultdict(list)
    for row in resources:
        grouped[row['facility_id']].append(row)
    if not directory or (set(states) | set(grouped) | set(services)) - set(directory):
        raise ValueError('Missing directory or unknown facility evidence')
    if set(states) != set(directory):
        raise ValueError('Missing hospital status evidence; batch rejected')
    snapshots = []
    for fid, h in sorted(directory.items()):
        if h['simulated'] is not True and h['simulated'] not in ('True', 'true'):
            raise ValueError('Only synthetic hospital records supported')
        status = states[fid]
        if status['readiness'] not in ('ready', 'unavailable', 'uncertain'):
            raise ValueError('Invalid facility readiness')
        rs = []
        for r in sorted(grouped[fid], key=lambda r: r['resource_type']):
            observed = _time(r['observed_at'])
            rs.append(dict(resource_type=r['resource_type'], total=int(r['total']), available=int(r['available']),
                           observed_at=observed, valid_until=observed+timedelta(minutes=ttl_minutes), source_ref=r['source_ref']))
        kw = status['available_kw']
        power = dict(supply_state=status['supply_state'], backup_state=status['backup_state'],
                     available_kw=None if kw is None or kw == '' else float(kw),
                     observed_at=_time(status['observed_at']), valid_until=_time(status['valid_until']), source_ref=status['source_ref'])
        data = HospitalInput(facility_id=fid, location={'lat':float(h['latitude']), 'lon':float(h['longitude'])},
            facility_group=h['facility_group'], critical_kw=float(h['critical_kw']), resources=rs,
            services=sorted([Service.model_validate(s) for s in services.get(fid, [])], key=lambda s:s.care_need),
            power=power, test_clock=now)
        snapshot = monitor(data)
        # A negative facility-level source reading is an additional gate, never
        # positive evidence that a particular medical service is available.
        if status['readiness'] != 'ready':
            snapshot.alerts.append('SOURCE_FACILITY_'+status['readiness'].upper())
            if snapshot.power.fresh(now) and status['readiness']=='unavailable':
                snapshot.readiness = 'unavailable'
            elif snapshot.readiness == 'ready':
                snapshot.readiness = 'uncertain'
        snapshots.append(HospitalSnapshot.model_validate(snapshot.model_dump()))
    return snapshots


def from_csv(root=ROOT, **options):
    rows = []
    for name in TABLES:
        with (Path(root)/'datasets'/f'{name}.csv').open(encoding='utf-8-sig', newline='') as f:
            rows.append(list(DictReader(f)))
    return build_snapshots(*rows, **options)


def from_db(engine, **options):
    """Consistent PostgreSQL read; no mutations to the original tables."""
    with engine.connect() as conn:
        if conn.dialect.name == 'postgresql':
            conn = conn.execution_options(isolation_level='REPEATABLE READ')
        with conn.begin():
            rows = [[dict(r) for r in conn.execute(text(f'SELECT * FROM {name}')).mappings()] for name in TABLES]
    return build_snapshots(*rows, **options)
