"""Reproducible synthetic Healthcare v3 starter data. No external services."""
import csv, json, random, math, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parent
D=ROOT/'datasets'; M=ROOT/'mock_integrations'
CLOCK=datetime(2026,12,5,10,42,tzinfo=timezone(timedelta(hours=2)))
R=random.Random(42)
def ts(t=CLOCK): return t.isoformat(timespec='seconds')
def uid(): return str(uuid.UUID(int=R.getrandbits(128),version=4))
def csvout(name, rows):
    with (D/name).open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
def jout(path, data): path.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
A={'H1':'healthcare.intake-assessment','H2':'healthcare.hospital-monitoring','H3':'healthcare.hospital-recommendation','H4':'healthcare.ambulance-planning','H5':'healthcare.preparation-handover','C3':'emergency.crisis-coordination','C4':'emergency.resource-dispatch','T2':'transportation.road-status','T5':'transportation.transportation-coordination','E1':'energy.energy-monitoring','B5':'waste.coordination','ED1':'education.city-data'}
def env(src,dst,rel,kind,payload,ctx,event=None,task=None,status=None,location=None):
    e=dict(schema_version='3.0',message_id=uid(),message_type=kind,source_module=A[src].split('.')[0],source_agent_id=A[src],target_module=A[dst].split('.')[0],correlation_id=ctx['correlation_id'],timestamp=ts(),simulated=True,scenario_id=ctx['scenario_id'],payload=payload,relationship_id=rel)
    if ctx.get('incident_id'): e['incident_id']=ctx['incident_id']
    if event: e['event_type']=event
    if task: e['task_id']=task
    if status: e['status']=status
    if location: e['location']=location
    return e
def ctx(s, i=None):
    c=dict(correlation_id=uid(),scenario_id=s)
    if i is not None: c['incident_id']=f'INC-20261205-{i:04d}'
    return c
def event(src,dst,rel,name,p,c,loc=None): return env(src,dst,rel,'event',p,c,event=name,location=loc)
def task(src,dst,rel,name,p,result,c,fail=None,loc=None):
    tid=uid(); base={'task_type':name}; q=env(src,dst,rel,'task_request',{**base,**p},c,task=tid,location=loc)
    ack=env(dst,src,rel,'task_ack',base,c,task=tid,status='accepted')
    end=env(dst,src,rel,'task_status',{**base,**({'reason_code':fail} if fail else result)},c,task=tid,status='failed' if fail else 'completed')
    return [q,ack,end]
def generate():
    D.mkdir(exist_ok=True); M.mkdir(exist_ok=True); R.seed(42)
    hospitals=[]; resources=[]; statuses=[]; history=[]
    for i in range(1,11):
        fid='FAC-DEMO-01' if i==1 else f'HOSP-LOCAL-{i:02d}'
        # Fictional coordinates for local geometry tests, not real facility locations.
        lat=round(31.53+(i-1)*.003,6); lon=round(35.10+(i-1)*.002,6)
        hospitals.append(dict(facility_id=fid,name=f'Synthetic Hospital {i:02d}',latitude=lat,longitude=lon,facility_group='HOSPITALS-DEMO',critical_kw=25+i*5,source_ref=f'LOCAL-HOSP-{i:02d}',simulated=True))
        cap={'general_bed':50+i*10,'icu_bed':5+i,'operating_room':2+i%4,'ventilator':4+i,'ct_scanner':1+i%2,'dialysis_station':3+i%5}
        for k,total in cap.items():
            free=max(0,int(total*(.3+R.random()*.3)))
            if i==1 and k in ('operating_room','icu_bed'): free=2
            resources.append(dict(facility_id=fid,resource_type=k,total=total,available=free,observed_at=ts(),source_ref=f'LOCAL-HOSP-{i:02d}'))
        # Snapshot is normal baseline; power fixture is a separate alternative scenario.
        statuses.append(dict(facility_id=fid,supply_state='available',backup_state='available',available_kw=80+i*10,readiness='ready',observed_at=ts(),valid_until=ts(CLOCK+timedelta(minutes=20)),source_ref=f'LOCAL-BASE-{i:02d}'))
        start=CLOCK.replace(minute=0)-timedelta(hours=2159)
        occ=int(cap['general_bed']*.63)
        for h in range(2160):
            at=start+timedelta(hours=h); prev=occ
            # Intraday / weekly pattern with occupancy feedback; not empirical.
            peak=(1+math.sin((at.hour-8)*2*math.pi/24))/2
            arrivals=min(cap['general_bed']-occ,max(0,round(1+4*peak+R.gauss(0,1)+(at.weekday()<5))))
            discharges=min(occ+arrivals,max(0,round(2+2*(1-peak)+(occ-cap['general_bed']*.65)*.22+R.gauss(0,1))))
            occ=prev+arrivals-discharges
            history.append(dict(facility_id=fid,observed_at=ts(at),total_beds=cap['general_bed'],occupied_start=prev,admissions=arrivals,discharges=discharges,occupied_end=occ,available_beds=cap['general_bed']-occ,occupancy_rate=round(occ/cap['general_bed'],6),source_ref='LOCAL-HISTORY-SYNTHETIC'))
        next(x for x in resources if x['facility_id']==fid and x['resource_type']=='general_bed')['available']=cap['general_bed']-occ
    csvout('hospitals.csv',hospitals); csvout('hospital_resources.csv',resources); csvout('hospital_status.csv',statuses); csvout('hospital_history.csv',history)
    incident=[]; replies=[]; waste=[]
    for i in range(1,201):
        c=ctx('SCN-medical-01',i); count=1+(i-1)%5; critical=min(count,i%3)
        needs=['emergency_department']+(['icu_bed','emergency_surgery'] if critical else [])
        if i==1: count=2; critical=1; needs=['emergency_department','icu_bed','emergency_surgery']
        p=dict(category=['road_accident','building_fire','medical_emergency'][(i-1)%3],observed_at=ts(),source_kind='synthetic_professional_assessment',reliability=1.0,patient_count=count,critical_count=critical,care_needs=needs)
        incident.append(event('C3','H1','R11','emergency.incident.verified',p,c,{'lat':31.529,'lon':35.098}))
        fid=hospitals[(i-1)%10]['facility_id']; avail={r['resource_type']:r['available'] for r in resources if r['facility_id']==fid}; accepted=i%5!=0 and avail['general_bed']>=count and (not critical or (avail['icu_bed']>=critical and avail['operating_room']>=1))
        replies.append(dict(response_id=f'RESP-{i:04d}',incident_id=c['incident_id'],facility_id=fid,confirmed=accepted,confirmed_needs=needs if accepted else [],response_text='Synthetic hospital confirms the requested services.' if accepted else 'Synthetic hospital cannot confirm required services; reassessment required.',observed_at=ts(),valid_until=ts(CLOCK+timedelta(minutes=10)),source_ref=f'LOCAL-RECEPTION-{i:04d}',simulated=True))
    for i in range(1,101):
        waste.append(dict(pickup_id='PICKUP-DEMO-01' if i==1 else f'PICKUP-LOCAL-{i:03d}',facility_id=hospitals[(i-1)%10]['facility_id'],waste_type='synthetic_medical_waste',quantity_kg=10 if i==1 else round(R.uniform(1,19),1),containers_count=2 if i==1 else R.randint(1,4),ready_at=ts(),approval_ref=f'APR-LOCAL-WASTE-{i:03d}',source_ref='FIX-MEDWASTE-01' if i==1 else f'LOCAL-WASTE-{i:03d}'))
    jout(D/'hospital_responses.json',replies); csvout('hospital_responses_import.csv',[{**r,'confirmed_needs':json.dumps(r['confirmed_needs'])} for r in replies]); csvout('medical_waste.csv',waste); jout(M/'emergency_incidents.json',incident)
    # Local provider fixtures, not published envelopes.
    jout(M/'ambulances.json',[dict(resource_id=f'AMB-LOCAL-{i:02d}',resource_type='ambulance',available=i!=5,location={'lat':31.529,'lon':35.098},simulated=True) for i in range(1,6)])
    c={k:incident[0][k] for k in ('correlation_id','scenario_id','incident_id')}
    origin=incident[0]['location']; destination={'lat':hospitals[0]['latitude'],'lon':hospitals[0]['longitude']}; until=ts(CLOCK+timedelta(minutes=10)); fid=hospitals[0]['facility_id']
    route=dict(route_id='ROUTE-LOCAL-01',geometry={'type':'LineString','coordinates':[[origin['lon'],origin['lat']],[destination['lon'],destination['lat']]]},eta_s=300,road_state_version=1,valid_until=until)
    q=dict(origin=origin,destination=destination,mode='ambulance',purpose='medical_transport')
    rt=task('H4','T5','R01','transportation.route.plan',q,route,c)
    alt={**route,'route_id':'ROUTE-LOCAL-02','geometry':{'type':'LineString','coordinates':[[origin['lon'],origin['lat']],[35.099,31.531],[destination['lon'],destination['lat']]]},'eta_s':420,'road_state_version':2}
    cr=ctx('SCN-road-medical',201)
    closed=event('T2','H4','R01','transportation.road.closed',dict(segment_id='SEG-DEMO-01',effective_from=ts(),effective_until=until,road_state_version=2,approval_ref='APR-LOCAL-ROAD-01'),cr)
    reopened=event('T2','H4','R01','transportation.road.reopened',dict(segment_id='SEG-DEMO-01',effective_from=ts(),road_state_version=3,approval_ref='APR-LOCAL-ROAD-02'),cr)
    jout(M/'road_events.json',[closed,reopened]); jout(M/'transportation_routes.json',rt+task('H4','T5','R01','transportation.route.plan',{**q,'avoid_segment_ids':['SEG-DEMO-01']},alt,cr)+task('H4','T5','R01','transportation.route.plan',q,{},ctx('SCN-road-medical',202),fail='NO_ROUTE')+task('H4','T5','R01','transportation.corridor.assess',dict(route_id=alt['route_id'],road_state_version=2,reason='synthetic priority advisory'),dict(route_id=alt['route_id'],road_state_version=2,corridor_state='review_required',valid_until=until),cr))
    # A full expected trace; all messages share incident and correlation. Not runtime evidence.
    requirements=event('H1','C3','R11','healthcare.medical.requirements',dict(patient_count=incident[0]['payload']['patient_count'],care_needs=incident[0]['payload']['care_needs'],assessment_state='structured',source_ref='LOCAL-ASSESSMENT-01'),c)
    reserve=task('H4','C4','R11','emergency.resource.reserve',dict(plan_id='PLAN-LOCAL-01',plan_version=1,resource_type='ambulance',requested_until=until),dict(reservation_id='RES-LOCAL-01',resource_id='AMB-LOCAL-01',expires_at=until),c)
    plan=dict(plan_id='PLAN-LOCAL-01',plan_version=1,facility_id=fid,route_id=route['route_id'],eta_s=route['eta_s'],road_state_version=1,reception_status='confirmed',reservation_id='RES-LOCAL-01',approval_ref='APR-LOCAL-HUMAN-01',valid_until=until)
    approved=event('H5','C4','R11','healthcare.transport.plan',plan,c)
    dispatch_req={k:plan[k] for k in ('reservation_id','plan_id','plan_version','approval_ref','route_id','road_state_version')}
    dispatch=task('H5','C4','R11','emergency.resource.dispatch',dispatch_req,dict(dispatch_id='DISP-LOCAL-01',resource_id='AMB-LOCAL-01',dispatched_at=ts()),c)
    handover=event('H5','C3','R11','healthcare.handover.completed',dict(plan_id=plan['plan_id'],plan_version=1,dispatch_id='DISP-LOCAL-01',facility_id=fid,completed_at=ts(CLOCK+timedelta(minutes=5))),c)
    handover['timestamp']=handover['payload']['completed_at']
    jout(M/'phase1_expected_trace.json',[incident[0],requirements,*rt,*reserve,approved,*dispatch,handover])
    jout(M/'local_plan_approval.json',dict(plan_id=plan['plan_id'],plan_version=1,incident_id=c['incident_id'],response_id=replies[0]['response_id'],facility_id=fid,approval_ref=plan['approval_ref'],approved=True,approved_at=ts(),valid_until=until,simulated=True))
    # Alternative negative scenarios are independent replay cases, not concurrent activity.
    neg=[]
    for i,reason in enumerate(['APPROVAL_REQUIRED','STALE_DATA','CONFLICT','INSUFFICIENT_CAPACITY'],203):
        cc=ctx('SCN-medical-01',i)
        p={**dispatch_req,'plan_id':f'PLAN-NEG-{i}','reservation_id':f'RES-NEG-{i}'}
        neg.append(dict(case_id=f'NEG-{i}',precondition={'APPROVAL_REQUIRED':'No matching recorded approval for this plan version','STALE_DATA':'Reservation or route expired at evaluation clock','CONFLICT':'Plan already dispatched or invalidated','INSUFFICIENT_CAPACITY':'No eligible available resource'}[reason],expected_reason=reason,messages=task('H5','C4','R11','emergency.resource.dispatch',p,{},cc,fail=reason)))
    jout(M/'negative_cases.json',neg)
    inv=event('H5','C4','R11','healthcare.transport.invalidated',dict(plan_id='PLAN-LOCAL-01',plan_version=1,reservation_id='RES-LOCAL-01',reason_code='STALE_DATA'),c)
    jout(M/'invalidation_example.json',[inv])
    energy=[]
    for i in range(30):
        cc=ctx('SCN-hospital-power'); facility=hospitals[i%10]['facility_id']; st=['unavailable','available','limited'][i%3]
        p=dict(facility_id=facility,supply_state=st,backup_state='unknown' if i%3==0 else 'available',available_kw=None if i%3==0 else 100 if i%3==1 else 15,observed_at=ts(CLOCK-timedelta(minutes=20 if i==29 else 0)),valid_until=ts(CLOCK+timedelta(minutes=-5 if i==29 else 10)),source_ref='FIX-POWER-01' if i==0 else f'LOCAL-POWER-{i:02d}')
        energy.append(event('E1','H2','R08','energy.supply.status',p,cc))
    jout(M/'energy_events.json',energy)
    loads=[event('H2','E1','R08','healthcare.critical_load.summary',dict(facility_id=h['facility_id'],critical_kw=h['critical_kw'],observed_at=ts(),valid_until=until,source_ref=h['source_ref']),ctx('SCN-hospital-power')) for h in hospitals]
    jout(M/'critical_load_summaries.json',loads)
    wc=ctx('SCN-medical-waste'); wp=waste[0]; notice=event('H5','B5','R12','healthcare.medical_waste.ready',wp,wc); req={k:wp[k] for k in ('pickup_id','facility_id','approval_ref')}
    collected=task('H5','B5','R12','waste.medical_waste.collect',req,dict(pickup_id=wp['pickup_id'],collection_ref='COLL-LOCAL-01',collection_state='simulated_scheduled',approved_at=ts(),source_ref='FIX-MEDWASTE-01'),wc)
    jout(M/'waste_responses.json',[notice,*collected,*task('H5','B5','R12','waste.medical_waste.collect',{**req,'pickup_id':'PICKUP-LOCAL-002'}, {},ctx('SCN-medical-waste'),fail='APPROVAL_REQUIRED')])
    jout(M/'local_waste_service.json',dict(pickup_id=wp['pickup_id'],dedicated_capacity_kg=20,dedicated_service=True,healthcare_approval_ref=wp['approval_ref'],waste_operator_approval_ref='APR-LOCAL-B5-01',simulated=True))
    summary=event('H2','ED1','R10','healthcare.capacity.summary',dict(dataset_id='CAP-LOCAL-01',facility_group='HOSPITALS-DEMO',available_beds=sum(x['available'] for x in resources if x['resource_type']=='general_bed'),window_start=ts(CLOCK-timedelta(minutes=1)),window_end=ts(),source_ref='LOCAL-RESOURCE-SNAPSHOT',data_kind='observed'),ctx('SCN-city-learning'))
    jout(M/'education_capacity.json',[summary])
    jout(ROOT/'manifest.json',dict(version='0.1',contract_baseline='3.0 proposed',seed=42,test_clock=ts(),simulated=True,counts={'hospitals':len(hospitals),'hospital_resources':len(resources),'hospital_status':len(statuses),'hospital_history':len(history),'hospital_responses':len(replies),'medical_waste':len(waste),'emergency_incidents':len(incident)},notes=['Local IDs and coordinates require GIS mapping before joint tests.','Examples overlap across files; replay one scenario at a time.','No direct Water-to-Healthcare messages.']))
if __name__=='__main__': generate(); print('Synthetic datasets generated.')
