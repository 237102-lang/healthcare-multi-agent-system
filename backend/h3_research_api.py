"""Bounded synthetic research APIs; no external messages or shared schema changes."""
from copy import deepcopy
from typing import Literal
from datetime import timedelta
from fastapi import APIRouter
from backend.h3_api import scenario_input, evaluate
from backend.schemas.internal import CandidateInput, RouteSet
from backend.agents.h3_intelligence import compare

router=APIRouter(prefix='/h3/research',tags=['H3 research'])


def stress_input(size):
    data, routes, version=scenario_input('ranking')
    raw=data.model_dump(mode='json'); rr=routes.model_dump(mode='json')
    n_hospitals={10:2,50:5,100:10,500:10}[size]
    n_groups={10:5,50:10,100:20,500:50}[size]
    base=deepcopy(raw['snapshots'][0]); route=deepcopy(rr['routes'][0]); group=deepcopy(raw['groups'][0]); priorities={}
    raw['snapshots']=[]; rr['routes']=[]; raw['groups']=[]
    for i in range(n_hospitals):
        s=deepcopy(base); f=f'HOSP-STRESS-{i+1:02d}'; loc={'lat':31.53+i*.001,'lon':35.1+i*.001}
        s.update(facility_id=f,location=loc)
        # Deliberately constrained synthetic resources; distinct capacities and ETAs.
        bed=max(1,size//n_hospitals+(i%3-1)*2)
        icu=max(1,n_groups//n_hospitals+(i%3-1)); surgery=max(1,n_groups//n_hospitals)
        for r in s['resources']:
            cap={'general_bed':bed,'icu_bed':icu,'operating_room':surgery}.get(r['resource_type'])
            if cap is not None: r.update(total=cap+2,available=cap)
        raw['snapshots'].append(s)
        r=deepcopy(route); r.update(facility_id=f,route_id=f'STRESS-ROUTE-{i+1}',eta_s=180+i*45); r['geometry'][-1]=loc; rr['routes'].append(r)
    for i in range(n_groups):
        g=deepcopy(group); count=size//n_groups; gid=f'GROUP-STRESS-{i+1:02d}'
        g.update(group_id=gid,patient_count=count,resource_demand={'general_bed':count,'icu_bed':1,'operating_room':1},source_ref='STRESS-LAB')
        raw['groups'].append(g); priorities[gid]=int(i%4==0)
    raw['requirements'].update(patient_count=size,critical_count=0,source_ref='STRESS-LAB')
    return CandidateInput.model_validate(raw),RouteSet.model_validate(rr),version,priorities

def challenge_input():
    """Greedy trap: flexible group takes the only ICU-capable facility first."""
    inp,routes,version=scenario_input('ranking')
    raw=inp.model_dump(mode='json'); rr=routes.model_dump(mode='json')
    g=deepcopy(raw['groups'][0]); flexible=deepcopy(g)
    flexible.update(group_id='GROUP-FLEXIBLE',patient_count=2,care_needs=['emergency_department'],resource_demand={'general_bed':2},source_ref='CHALLENGE-LAB')
    g.update(group_id='GROUP-ICU',patient_count=2,source_ref='CHALLENGE-LAB')
    raw['groups']=[flexible,g]; raw['requirements'].update(patient_count=4,critical_count=0,source_ref='CHALLENGE-LAB')
    for i,s in enumerate(raw['snapshots']):
        for r in s['resources']:
            if r['resource_type']=='general_bed': r['available']=2
            if r['resource_type']=='icu_bed' and i==1: r['available']=0
        rr['routes'][i]['eta_s']=180 if i==0 else 300
    return CandidateInput.model_validate(raw),RouteSet.model_validate(rr),version,{'GROUP-FLEXIBLE':1}

@router.post('/compare/{size}')
def compare_size(size: Literal['trap','10','50','100','500'], mode: Literal['all','auto']='all'):
    result=compare(*(challenge_input() if size=='trap' else stress_input(int(size))), mode=mode)
    return dict(simulated=True,sent_to_hub=False,**result)

@router.post('/sensitivity')
def sensitivity():
    # Both eligible, distinct spare capacity; fixed reference prevents relative min-max extremes.
    inp,routes,version=scenario_input('ranking'); raw=inp.model_dump(mode='json')
    for s in raw['snapshots']:
        for r in s['resources']:
            if r['resource_type'] in ('general_bed','icu_bed','operating_room'):
                r.update(total=20,available=18 if s['facility_id']=='FAC-DEMO-01' else 3)
    inp=CandidateInput.model_validate(raw); result=evaluate(inp,routes,version,'ranking')
    demand=inp.groups[0].resource_demand
    facilities=[]
    for ranked in result['recommendation'].ranked_hospitals:
        s=next(s for s in inp.snapshots if s.facility_id==ranked.facility_id)
        r=next(r for r in routes.routes if r.route_id==ranked.route_id)
        caps={r.resource_type:r for r in s.resources}
        facilities.append(dict(id=s.facility_id,eta_minutes=r.eta_s/60,eta_score=1/(1+r.eta_s/600),capacity_score=min((caps[k].available-v)/caps[k].total for k,v in demand.items())))
    sweep=[]
    for w in range(0,101,5):
        scores={f['id']:w/100*f['eta_score']+(1-w/100)*f['capacity_score'] for f in facilities}
        winner=min(facilities,key=lambda f:(-scores[f['id']],f['eta_minutes'],f['id']))['id']
        sweep.append(dict(eta_weight=w,scores=scores,winner=winner))
    return dict(simulated=True,sent_to_hub=False,facilities=facilities,sweep=sweep,reference_eta_minutes=10,policy='Experimental stable score: 1/(1+ETA/600s); same ETA reference used by V0.7 ranking; weight sweep remains a research experiment.')

@router.post('/replan')
def replan():
    """Simulate a finite event stream; automatically re-evaluate after every event.
    Memory is a per-run audit trail, not persistence or live subscription.
    """
    inp,routes,version=scenario_input('ranking'); raw=inp.model_dump(mode='json'); rr=routes.model_dump(mode='json')
    history=[]; previous=None; alt=raw['snapshots'][1]; base=raw['snapshots'][0]
    initial_base=deepcopy(base)
    events=['Initial assessment','H4: faster road closed','H2: remaining hospital loses confirmed power','H4: faster road reopened','H2: capacity falls at faster hospital','H2: original hospital power restored']
    for i,event in enumerate(events):
        now=inp.now+timedelta(seconds=10*i); raw['now']=now.isoformat()
        if i in (1,3):
            version+=1
            for r in rr['routes']: r['road_state_version']=version
            rr['failures']=[{'facility_id':alt['facility_id'],'reason_code':'NO_ROUTE'}] if i==1 else []
        if i==2:
            base['power'].update(supply_state='unknown',available_kw=None); base['readiness']='uncertain'; base['snapshot_version']+=1
        if i==4:
            next(r for r in alt['resources'] if r['resource_type']=='icu_bed')['available']=0; alt['snapshot_version']+=1
        if i==5:
            base['power']=deepcopy(initial_base['power']); base['readiness']='ready'; base['snapshot_version']+=1
        current=evaluate(CandidateInput.model_validate(raw),RouteSet.model_validate(rr),version,'replan')
        rec=current['recommendation']; selected=rec.allocations[0].facility_id if rec.allocations else None
        history.append(dict(sequence=i+1,event=event,time=now.isoformat(),road_version=version,snapshot_versions={s['facility_id']:s['snapshot_version'] for s in raw['snapshots']},previous=previous,selected=selected,changed=i>0 and selected!=previous,decision=rec.decision_state,reason=rec.reason,exclusions=[x.model_dump() for x in rec.exclusions],timing_ms=current['timing_ms']['total']))
        previous=selected
    return dict(simulated=True,sent_to_hub=False,history=history,scope='Finite simulated event stream; per-run decision memory only; no live event listener or plan cancellation.')
