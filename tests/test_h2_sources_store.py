from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import csv
import pytest
from sqlalchemy import create_engine, text, select, func
from backend.agents.h2_sources import from_csv, from_db, build_snapshots, demo_services, TABLES
from backend.agents.h2_store import SnapshotStore, history
from backend.agents.h2_monitoring import monitor
from backend.schemas.internal import HospitalInput

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat('2026-12-05T10:42:00+02:00')


def raw():
    return [list(csv.DictReader((ROOT/'datasets'/f'{name}.csv').read_text(encoding='utf-8').splitlines())) for name in TABLES]


def snapshots(now=NOW):
    return from_csv(ROOT, now=now, services=demo_services(ROOT))


@pytest.fixture
def engine():
    e = create_engine('sqlite:///:memory:')
    # Mirror source row shapes only; real PostgreSQL schema is not modified.
    with e.begin() as c:
        for name, rows in zip(TABLES,raw()):
            keys = list(rows[0])
            c.execute(text(f'CREATE TABLE {name} ('+','.join(f'{k} TEXT' for k in keys)+')'))
            c.execute(text(f'INSERT INTO {name} ('+','.join(keys)+') VALUES ('+','.join(':'+k for k in keys)+')'),rows)
    history.create(e)
    yield e
    e.dispose()


def test_csv_explicit_service_evidence():
    s = snapshots()
    assert len(s)==10 and sum(len(x.resources) for x in s)==60
    assert s[0].facility_id=='FAC-DEMO-01' and s[0].readiness=='ready'
    assert all(x.readiness=='uncertain' and 'NO_SERVICE_EVIDENCE' in x.alerts for x in s[1:])
    assert s[0].resources[0].valid_until==NOW+timedelta(minutes=10)


def test_no_inferred_services():
    assert all(x.readiness=='uncertain' for x in from_csv(ROOT,now=NOW))


def test_expiry_boundary():
    s=snapshots(NOW+timedelta(minutes=10))[0]
    assert s.readiness=='uncertain' and any(x.startswith('RESOURCE_NOT_CURRENT') for x in s.alerts)


def test_bad_capacity_rejected():
    r=raw();r[1][0]['available']='999'
    with pytest.raises(ValueError): build_snapshots(*r,now=NOW)


def test_duplicate_and_missing_rejected():
    r=raw();r[1].append(deepcopy(r[1][0]))
    with pytest.raises(ValueError): build_snapshots(*r,now=NOW)
    r=raw();r[2].pop()
    with pytest.raises(ValueError): build_snapshots(*r,now=NOW)


def test_negative_status_gate():
    r=raw();r[2][0]['readiness']='unavailable'
    s=build_snapshots(*r,now=NOW,services=demo_services(ROOT))[0]
    assert s.readiness=='unavailable'
    assert 'SOURCE_FACILITY_UNAVAILABLE' in s.alerts


def test_db_source_matches_csv(engine):
    assert from_db(engine,now=NOW,services=demo_services(ROOT))==snapshots()


def test_version_on_change_and_idempotence(engine):
    store=SnapshotStore(engine)
    s=snapshots()[0]
    first=store.save_many([s])[0]
    assert first.changed and first.notify==('H3','H5') and first.snapshot.snapshot_version==1
    repeated=store.save_many([s])[0]
    assert not repeated.changed and repeated.notify==()
    later=snapshots(NOW+timedelta(minutes=1))[0]
    assert not store.save_many([later])[0].changed
    assert store.current(s.facility_id).test_clock==later.test_clock
    expired=snapshots(NOW+timedelta(minutes=10))[0]
    result=store.save_many([expired])[0]
    assert result.changed and result.snapshot.snapshot_version==2 and result.snapshot.readiness=='uncertain'
    with engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(history))==2


def test_clock_regression_after_unchanged_tick(engine):
    store=SnapshotStore(engine)
    store.save_many([snapshots()[0]])
    store.save_many([snapshots(NOW+timedelta(minutes=1))[0]])
    with pytest.raises(ValueError, match='clock regressed'): store.save_many([snapshots()[0]])


def test_atomic_rollback_on_unknown_facility(engine):
    store=SnapshotStore(engine)
    good=snapshots()[0]
    bad=good.model_copy(update={'facility_id':'ZZZ-unknown'})
    with pytest.raises(ValueError,match='Unknown facility'): store.save_many([good,bad])
    assert store.current(good.facility_id) is None


def test_version_survives_store_recreation(engine):
    s=snapshots()[0]
    SnapshotStore(engine).save_many([s])
    result=SnapshotStore(engine).save_many([snapshots(NOW+timedelta(minutes=10))[0]])[0]
    assert result.snapshot.snapshot_version==2


def test_regressed_power_rejected(engine):
    store=SnapshotStore(engine)
    s=snapshots()[0]
    store.save_many([s])
    data=HospitalInput.model_validate(s.model_dump(include=set(HospitalInput.model_fields)))
    data.power.observed_at=NOW-timedelta(minutes=1)
    with pytest.raises(ValueError,match='Power evidence regressed'): store.save_many([monitor(data)])
