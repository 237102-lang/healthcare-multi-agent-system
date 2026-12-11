"""Opt-in local smoke test for authenticated HTTP ingress + PostgreSQL audit.
Run only after migration and token configuration, with the local API running.
Creates a new synthetic correlation; does not alter hospital data.
"""
import os
from pathlib import Path
from uuid import uuid4
from copy import deepcopy
from dotenv import load_dotenv
import httpx
from backend.h3_api import scenario_input


def main():
    load_dotenv(Path(__file__).with_name('.env'),interpolate=False)
    token=os.getenv('H3_EVENT_TOKEN')
    if not token or len(token)<32: raise SystemExit('Configure H3_EVENT_TOKEN locally first.')
    inputs,routes,version=scenario_input('ranking')
    raw=inputs.model_dump(mode='json'); rr=routes.model_dump(mode='json')
    cid=str(uuid4()); raw['requirements']['context']['correlation_id']=cid; rr['context']['correlation_id']=cid
    first=dict(event_id=str(uuid4()),sequence=1,source='coordinator',inputs=raw,routes=rr,road_version=version)
    second=deepcopy(first); second.update(event_id=str(uuid4()),sequence=2,source='H4',road_version=version+1)
    for r in second['routes']['routes']: r['road_state_version']=version+1
    second['routes']['failures']=[{'facility_id':'HOSP-LAB-02','reason_code':'NO_ROUTE'}]
    with httpx.Client(base_url='http://127.0.0.1:8000',headers={'X-H3-Event-Token':token},timeout=15) as c:
        for event,expected in ((first,'HOSP-LAB-02'),(second,'FAC-DEMO-01')):
            r=c.post('/h3/events',json=event); r.raise_for_status(); d=r.json()
            assert d['selected']==expected and d['persisted'] and not d['duplicate']
            print(f"Sequence {d['sequence']}: {d['selected']} persisted")
        retry=c.post('/h3/events',json=second); retry.raise_for_status(); assert retry.json()['duplicate']
        r=c.get('/h3/events/history/'+cid); r.raise_for_status(); assert len(r.json()['history'])==2
        print('Duplicate safely handled; persisted history contains exactly 2 events.')
        print('Correlation ID for restart verification:',cid)

if __name__=='__main__': main()
