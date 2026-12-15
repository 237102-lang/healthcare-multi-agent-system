from datetime import timedelta
import pytest
from sqlalchemy import create_engine, text, select, func, update
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h2_sources import from_csv, demo_services
from backend.agents.h2_store import SnapshotStore, history
from backend.h2_persisted_local import PersistedReplay, read_current, consumer_view
from backend.h2_review_local import CLOCK, ROOT, read_json
from backend.h2_scheduler_local import run_scheduled

EVENT = read_json(ROOT/'mock_integrations/energy_events.json')[0]

@pytest.fixture
def setup(tmp_path):
    engine = create_engine('sqlite:///'+str(tmp_path/'h2.db'))
    snapshots = from_csv(now=CLOCK, services=demo_services())
    ids = [s.facility_id for s in snapshots]
    with engine.begin() as c:
        c.execute(text('CREATE TABLE hospitals (facility_id text PRIMARY KEY)'))
        c.execute(text('INSERT INTO hospitals VALUES (:fid)'), [{'fid':f} for f in ids])
    history.create(engine)
    clock = [0.0]
    store = SnapshotStore(engine)
    worker = AdaptiveMonitor(snapshots)
    def build(**kw):
        return PersistedReplay(worker,store,start=CLOCK,timer=lambda:clock[0],**kw)
    yield engine, ids, clock, store, build
    engine.dispose()


def rows(e):
    with e.connect() as c:
        return c.scalar(select(func.count()).select_from(history))


def test_initial_and_reader(setup):
    e,ids,_,_,build=setup
    r=build()
    assert rows(e)==10
    assert all(x['persisted'] and not x['notify'] for x in r.initial_reports())
    assert consumer_view(e,ids,CLOCK)==(1,True)


def test_energy_changes_persisted_consumers(setup):
    e,ids,_,_,build=setup
    r=build(); result=r.initial_energy(EVENT)
    assert result['version_changed'] and result['notify']==['H3','H5']
    assert rows(e)==11
    assert consumer_view(e,ids,CLOCK)==(0,False)
    assert read_current(e,ids)[0].snapshot_version==2


def test_duplicate_no_new_version(setup):
    e,ids,_,_,build=setup
    r=build(); r.initial_energy(EVENT)
    result=r.initial_energy(EVENT)
    assert not result['version_changed'] and not result['notify'] and rows(e)==11


def test_periodic_no_change_updates_last_check(setup):
    e,ids,t,_,build=setup
    r=build(); r.initial_energy(EVENT);r.start();t[0]=1
    reports,done=r.tick()
    assert len(reports)==10 and not done and rows(e)==11
    assert all(not x['version_changed'] for x in reports)
    assert all(s.test_clock==CLOCK+timedelta(minutes=1) for s in read_current(e,ids))


def test_expiry_reconnect(setup):
    e,ids,t,_,build=setup
    r=build();r.initial_energy(EVENT);r.start();t[0]=10
    reports,done=r.tick()
    assert len(reports)==10 and all(x['version_changed'] for x in reports)
    t[0]=11;r.tick()
    independent=create_engine(e.url)
    try:
        assert rows(independent)==21
        s=read_current(independent,ids)
        assert [x.snapshot_version for x in s]==[3]+[2]*9
        assert consumer_view(independent,ids,CLOCK+timedelta(minutes=11))==(0,False)
    finally:
        independent.dispose()


def test_failed_tick_does_not_advance(setup,monkeypatch):
    e,ids,t,store,build=setup
    r=build();r.initial_energy(EVENT);r.start();t[0]=10
    real=store.save_many
    def fail(_): raise RuntimeError('simulated DB failure')
    monkeypatch.setattr(store,'save_many',fail)
    with pytest.raises(RuntimeError):r.tick()
    assert r.state()[0]==CLOCK and rows(e)==11
    monkeypatch.setattr(store,'save_many',real)
    assert len(r.tick()[0])==10 and rows(e)==21


def test_failed_event_does_not_advance(setup,monkeypatch):
    e,ids,t,store,build=setup
    r=build();real=store.save_many
    def fail(_): raise RuntimeError('simulated DB failure')
    monkeypatch.setattr(store,'save_many',fail)
    with pytest.raises(RuntimeError):r.initial_energy(EVENT)
    assert rows(e)==10 and consumer_view(e,ids,CLOCK)==(1,True)
    monkeypatch.setattr(store,'save_many',real)
    assert r.initial_energy(EVENT)['snapshot']['snapshot_version']==2


def test_reject_existing_history(setup):
    *_,build=setup
    build()
    with pytest.raises(ValueError,match='empty'):build()


def test_reader_reject_missing_or_duplicate(setup):
    e,ids,_,_,build=setup
    build()
    for bad in [[],[ids[0],ids[0]],ids+['UNKNOWN']]:
        with pytest.raises(ValueError):read_current(e,bad)


def test_reader_reject_future_check(setup):
    e,ids,_,_,build=setup
    build()
    with pytest.raises(ValueError,match='precedes'): consumer_view(e,ids,CLOCK-timedelta(seconds=1))


def test_actual_scheduler_with_persistence(setup):
    pytest.importorskip('apscheduler')
    e,ids,_,store,_=setup
    worker=AdaptiveMonitor(from_csv(now=CLOCK,services=demo_services()))
    r=PersistedReplay(worker,store,start=CLOCK,speed=600,minutes=11)
    r.initial_energy(EVENT)
    run_scheduled(r,lambda x: None,interval=.03,timeout=10)
    assert rows(e)==21
    assert consumer_view(e,ids,r.state()[0])==(0,False)
