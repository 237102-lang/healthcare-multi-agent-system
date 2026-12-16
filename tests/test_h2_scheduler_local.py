from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import json
import pytest
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h2_sources import from_csv, demo_services
from backend.h2_scheduler_local import CLOCK, ScheduledReplay, run_scheduled

ROOT = Path(__file__).resolve().parents[1]
EVENT = json.loads((ROOT/'mock_integrations/energy_events.json').read_text())[0]

@pytest.fixture
def make():
    def build(**kwargs):
        t = [0.0]
        w = AdaptiveMonitor(from_csv(now=CLOCK, services=demo_services()))
        return ScheduledReplay(w,start=CLOCK,timer=lambda:t[0],**kwargs), t
    return build


def test_tick_before_start(make):
    w,t=make()
    with pytest.raises(RuntimeError): w.tick()


def test_double_start(make):
    w,t=make(); w.start()
    with pytest.raises(RuntimeError): w.start()


def test_initial_event_and_duplicate(make):
    w,t=make(); r=w.initial_energy(EVENT)
    assert r['snapshot']['snapshot_version']==2 and r['notify']==['H3','H5']
    assert not w.initial_energy(EVENT)['notify']
    w.start()
    with pytest.raises(RuntimeError): w.initial_energy(EVENT)


def test_automatic_due_checks(make):
    w,t=make(); w.initial_energy(EVENT); w.start(); t[0]=1
    r,done=w.tick()
    assert len(r)==10 and not done and all(not x['notify'] for x in r)
    assert w.state()[0]==CLOCK+timedelta(minutes=1)
    assert w.tick()==([],False)


def test_expiry_and_completion(make):
    w,t=make(); w.initial_energy(EVENT); w.start(); t[0]=10
    r,done=w.tick()
    assert len(r)==10 and not done and all(x['risk']['current_occupancy'] is None for x in r)
    assert all(x['notify']==['H3','H5'] for x in r)
    t[0]=50
    r,done=w.tick()
    assert done and w.state()[0]==CLOCK+timedelta(minutes=11)
    assert w.tick()==([],True)


def test_monotonic_guard(make):
    w,t=make();w.start();t[0]=2;w.tick();t[0]=1
    assert w.tick()==([],False)
    assert w.state()[0]==CLOCK+timedelta(minutes=2)


def test_concurrent_ticks(make):
    w,t=make();w.initial_energy(EVENT);w.start();t[0]=1
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:w.tick(),range(4)))
    assert sum(len(r) for r,_ in results)==10


@pytest.mark.parametrize('args',[{'speed':0},{'speed':601},{'speed':float('nan')},{'minutes':0},{'minutes':61}])
def test_invalid_options(make,args):
    with pytest.raises(ValueError): make(**args)


def test_actual_apscheduler():
    pytest.importorskip('apscheduler')
    w=ScheduledReplay(AdaptiveMonitor(from_csv(now=CLOCK,services=demo_services())),
                      start=CLOCK,speed=600,minutes=1.1)
    w.initial_energy(EVENT); reports=[]
    run_scheduled(w,reports.append,interval=.03,timeout=5)
    assert len(reports)==10
    assert w.state()[0]==CLOCK+timedelta(minutes=1.1)


def test_scheduler_callback_failure():
    pytest.importorskip('apscheduler')
    w=ScheduledReplay(AdaptiveMonitor(from_csv(now=CLOCK,services=demo_services())),
                      start=CLOCK,speed=600,minutes=2)
    w.initial_energy(EVENT)
    def fail(_): raise ValueError('test callback failure')
    with pytest.raises(RuntimeError,match='Scheduled replay failed'):
        run_scheduled(w,fail,interval=.03,timeout=5)
