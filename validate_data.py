"""Local fixture integrity checks, not Hub/partner acceptance testing."""
import csv,json,uuid,collections,datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parent; D=ROOT/'datasets'; M=ROOT/'mock_integrations'
def read(n): return list(csv.DictReader((D/n).open(encoding='utf-8')))
def j(p): return json.loads(p.read_text(encoding='utf-8'))
def dt(s):
    x=datetime.datetime.fromisoformat(s); assert x.tzinfo is not None; return x
def main():
    h=read('hospitals.csv'); ids={r['facility_id'] for r in h}; assert len(ids)==len(h)==10
    res=read('hospital_resources.csv'); assert len({(r['facility_id'],r['resource_type']) for r in res})==len(res)==60
    for r in res: assert r['facility_id'] in ids and 0<=int(r['available'])<=int(r['total']); dt(r['observed_at'])
    for r in h: assert -90<=float(r['latitude'])<=90 and -180<=float(r['longitude'])<=180 and r['simulated']=='True'
    st=read('hospital_status.csv'); assert {r['facility_id'] for r in st}==ids
    for r in st: assert dt(r['valid_until'])>=dt(r['observed_at'])
    hist=read('hospital_history.csv'); last={}; counts=collections.Counter()
    for r in hist:
        fid=r['facility_id']; total,start,a,d,end,free=map(int,[r[k] for k in ('total_beds','occupied_start','admissions','discharges','occupied_end','available_beds')]); at=dt(r['observed_at'])
        assert fid in ids and 0<=start<=total and 0<=end<=total and a>=0 and d>=0 and end==start+a-d and free==total-end and abs(float(r['occupancy_rate'])-end/total)<1e-6
        if fid in last: assert last[fid][0]+datetime.timedelta(hours=1)==at and last[fid][1]==start
        last[fid]=(at,end,free); counts[fid]+=1
    assert len(hist)==21600 and set(counts.values())=={2160}
    for r in res:
        if r['resource_type']=='general_bed': assert int(r['available'])==last[r['facility_id']][2]
    inc=j(M/'emergency_incidents.json'); incident_ids={r['incident_id'] for r in inc}; assert len(inc)==len(incident_ids)==200
    for e in inc: p=e['payload']; assert 0<=p['critical_count']<=p['patient_count'] and 0<=p['reliability']<=1
    replies=j(D/'hospital_responses.json'); assert len(replies)==200 and len({r['response_id'] for r in replies})==200
    for r in replies: assert r['facility_id'] in ids and r['incident_id'] in incident_ids and dt(r['observed_at'])<=dt(r['valid_until']) and (r['confirmed'] or not r['confirmed_needs'])
    waste=read('medical_waste.csv'); assert len(waste)==len({r['pickup_id'] for r in waste})==100
    for r in waste: assert r['facility_id'] in ids and float(r['quantity_kg'])>0 and int(r['containers_count'])>0
    # Check common envelope shape and task correlation across example collections.
    event_fields={
      'emergency.incident.verified':'category observed_at source_kind reliability patient_count critical_count care_needs',
      'healthcare.medical.requirements':'patient_count care_needs assessment_state source_ref',
      'healthcare.transport.plan':'plan_id plan_version facility_id route_id eta_s road_state_version reception_status reservation_id approval_ref valid_until',
      'healthcare.handover.completed':'plan_id plan_version dispatch_id facility_id completed_at',
      'healthcare.transport.invalidated':'plan_id plan_version reservation_id reason_code',
      'transportation.road.closed':'segment_id effective_from road_state_version approval_ref effective_until',
      'transportation.road.reopened':'segment_id effective_from road_state_version approval_ref',
      'energy.supply.status':'facility_id supply_state backup_state available_kw observed_at valid_until source_ref',
      'healthcare.critical_load.summary':'facility_id critical_kw observed_at valid_until source_ref',
      'healthcare.capacity.summary':'dataset_id facility_group available_beds window_start window_end source_ref data_kind',
      'healthcare.medical_waste.ready':'pickup_id facility_id waste_type quantity_kg containers_count ready_at approval_ref source_ref'}
    tasks={
      'transportation.route.plan':('origin destination mode purpose','route_id geometry eta_s road_state_version valid_until'),
      'transportation.corridor.assess':('route_id road_state_version reason','route_id corridor_state road_state_version valid_until'),
      'emergency.resource.reserve':('plan_id plan_version resource_type requested_until','reservation_id resource_id expires_at'),
      'emergency.resource.dispatch':('reservation_id plan_id plan_version approval_ref route_id road_state_version','dispatch_id resource_id dispatched_at'),
      'waste.medical_waste.collect':('pickup_id facility_id approval_ref','pickup_id collection_ref collection_state approved_at source_ref')}
    directions={'R01':{'transportation','healthcare'},'R11':{'emergency','healthcare'},'R08':{'energy','healthcare'},'R10':{'education','healthcare'},'R12':{'waste','healthcare'}}
    seen={}; groups=collections.defaultdict(list)
    for path in M.glob('*.json'):
        obj=j(path)
        if not isinstance(obj,list): continue
        for item in obj:
            for e in item.get('messages',[item]):
                if 'schema_version' not in e: continue
                mid=e['message_id']; assert uuid.UUID(mid).version==uuid.UUID(e['correlation_id']).version==4
                if mid in seen: assert e==seen[mid]; continue
                seen[mid]=e; p=e['payload']; kind=e['message_type']; dt(e['timestamp'])
                assert e['schema_version']=='3.0' and e['simulated'] is True and e['source_agent_id'].startswith(e['source_module']+'.') and {e['source_module'],e['target_module']}==directions[e['relationship_id']]
                if kind=='event':
                    assert 'task_id' not in e and 'status' not in e and set(event_fields[e['event_type']].split())<=p.keys()
                else:
                    assert 'event_type' not in e and uuid.UUID(e['task_id']).version==4
                    req,result=tasks[p['task_type']]; groups[e['task_id']].append(e)
                    if kind=='task_request': assert 'status' not in e and set(req.split())<=p.keys()
                    elif kind=='task_ack': assert e['status']=='accepted'
                    elif e['status']=='completed': assert set(result.split())<=p.keys()
                    else: assert e['status']=='failed' and 'reason_code' in p
                for k,v in p.items():
                    if k.endswith('_at') or k in ('valid_until','requested_until','expires_at','effective_from','effective_until','window_start','window_end'): dt(v)
                if p.get('corridor_state'): assert p['corridor_state'] in ('review_required','not_authorized')
                if p.get('collection_state'): assert p['collection_state']=='simulated_scheduled'
                if e.get('event_type')=='energy.supply.status': assert p['available_kw'] is None or p['available_kw']>=0
    for tid,es in groups.items():
        assert len(es)==3
        q,a,s=sorted(es,key=lambda x:['task_request','task_ack','task_status'].index(x['message_type']))
        for e in (a,s):
            assert all(e.get(k)==q.get(k) for k in ('task_id','correlation_id','incident_id','relationship_id')) and e['source_module']==q['target_module'] and e['target_module']==q['source_module'] and e['payload']['task_type']==q['payload']['task_type']
    trace=j(M/'phase1_expected_trace.json'); assert len({x['correlation_id'] for x in trace})==len({x['incident_id'] for x in trace})==1
    approval=j(M/'local_plan_approval.json'); plan=next(e['payload'] for e in trace if e.get('event_type')=='healthcare.transport.plan'); assert approval['approval_ref']==plan['approval_ref'] and approval['plan_version']==plan['plan_version'] and approval['approved']
    assert len([x for x in trace if x.get('message_type')=='task_status' and x['payload']['task_type']=='emergency.resource.dispatch' and x['status']=='completed'])==1
    print(f'PASS: {len(h)} hospitals, {len(res)} resource rows, {len(hist)} hourly rows, {len(replies)} responses, {len(waste)} waste records, {len(inc)} incidents.')
    print(f'PASS: {len(seen)} unique example messages, {len(groups)} task lifecycles; phase 1 correlation and approval checks.')
    print('Scope: local integrity and selected v3 fields only; no live Hub, clinical, GIS, PostgreSQL or partner acceptance test.')
if __name__=='__main__': main()
