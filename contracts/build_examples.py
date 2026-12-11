"""Build local internal examples from existing synthetic fixtures. No live calls."""
import json,csv
from pathlib import Path
from backend.schemas import internal as m
ROOT=Path(__file__).resolve().parents[1]
def load(name): return json.loads((ROOT/name).read_text())
def rows(name): return list(csv.DictReader((ROOT/name).open(encoding='utf-8')))
trace=load('mock_integrations/phase1_expected_trace.json'); e=trace[0]; now=e['timestamp']; expiry='2026-12-05T10:52:00+02:00'
ctx=m.Context(incident_id=e['incident_id'],correlation_id=e['correlation_id'],scenario_id=e['scenario_id'],test_clock=now)
i=m.Incident(context=ctx,location=e['location'],**e['payload'],source_ref='LOCAL-ASSESSMENT-01',report_text='Synthetic assessment: 2 patients, 1 critical; emergency department, ICU bed and emergency surgery explicitly required.')
req=m.MedicalRequirements(context=ctx,location=i.location,patient_count=i.patient_count,critical_count=i.critical_count,care_needs=i.care_needs,assessment_state='structured',source_ref=i.source_ref)
# Service readiness below is NEW LOCAL SYNTHETIC evidence, not derived from resource totals.
hosp=rows('datasets/hospitals.csv')[0]; fid=hosp['facility_id']; resources=[m.Resource(resource_type=r['resource_type'],total=int(r['total']),available=int(r['available']),observed_at=r['observed_at'],valid_until=expiry,source_ref=r['source_ref']) for r in rows('datasets/hospital_resources.csv') if r['facility_id']==fid]
status=rows('datasets/hospital_status.csv')[0]; power=m.Power(supply_state=status['supply_state'],backup_state=status['backup_state'],available_kw=float(status['available_kw']),observed_at=status['observed_at'],valid_until=status['valid_until'],source_ref=status['source_ref'])
hi=m.HospitalInput(facility_id=fid,location={'lat':float(hosp['latitude']),'lon':float(hosp['longitude'])},facility_group=hosp['facility_group'],critical_kw=float(hosp['critical_kw']),resources=resources,services=[m.Service(care_need=n,readiness='ready',observed_at=now,valid_until=expiry,source_ref='LOCAL-SERVICE-DEMO-01') for n in req.care_needs],power=power,test_clock=now)
snap=m.HospitalSnapshot(**hi.model_dump(),snapshot_version=1,readiness='ready')
group=m.Group(group_id='GROUP-LOCAL-01',patient_count=2,care_needs=req.care_needs,resource_demand={'general_bed':2,'icu_bed':1,'operating_room':1},source_ref='LOCAL-GROUP-DEMO-01') # illustrative demand only, not a clinical rule
ci=m.CandidateInput(requirements=req,snapshots=[snap],groups=[group],now=now); cs=m.CandidateSet(context=ctx,origin=i.location,candidates=[m.Candidate(facility_id=fid,location=hi.location,snapshot_version=1)])
rp=trace[4]['payload']; route=m.Route(facility_id=fid,route_id=rp['route_id'],geometry=[{'lat':lat,'lon':lon} for lon,lat in rp['geometry']['coordinates']],eta_s=rp['eta_s'],road_state_version=rp['road_state_version'],valid_until=rp['valid_until'],source_ref=trace[4]['message_id'])
rs=m.RouteSet(context=ctx,routes=[route]); ri=m.RankingInput(inputs=ci,candidates=cs,routes=rs,current_road_state_version=1)
rec=m.Recommendation(context=ctx,decision_state='proposed',patient_count=2,ranked_hospitals=[m.RankedHospital(facility_id=fid,route_id=route.route_id,snapshot_version=1,score=1.0,rank=1,reason='Illustrative score; one eligible facility')],allocations=[m.Allocation(facility_id=fid,group_ids=[group.group_id],assigned_patients=2,resource_demand=group.resource_demand)],unassigned_patients=0,reason='Illustrative allocation; not solver output')
tr=m.TransportRequest(context=ctx,plan_id='PLAN-LOCAL-01',plan_version=1,facility_id=fid,patient_count=2,care_needs=req.care_needs,snapshot_version=1,resource_demand=group.resource_demand,route=route)
res=m.Reservation(**{k:trace[7]['payload'][k] for k in ('reservation_id','resource_id','expires_at')},source_ref=trace[7]['message_id'],capacity_patients=2,capacity_source_ref='LOCAL-AMB-CAPACITY-DEMO-01'); plan=m.TransportPlan(**tr.model_dump(),reservation=res,valid_until=expiry); result=m.TransportResult(context=ctx,plan_id=tr.plan_id,plan_version=1,state='planned',plan=plan)
raw=load('datasets/hospital_responses.json')[0]; reception=m.Reception(incident_id=ctx.incident_id,facility_id=fid,plan_id=tr.plan_id,plan_version=1,response_id=raw['response_id'],status='confirmed',confirmed_needs=raw['confirmed_needs'],confirmed_patient_count=2,response_text=raw['response_text'],observed_at=raw['observed_at'],valid_until=raw['valid_until'],source_ref=raw['source_ref']) # count/version added local mock confirmation, not assumed from bool
ap=load('mock_integrations/local_plan_approval.json'); ap.pop('simulated'); approval=m.Approval(**ap)
pi=m.PreparationInput(plan=plan,reception=reception,approval=approval,current_snapshot=snap,current_road_state_version=1,now=now)
pr=m.PreparationResult(context=ctx,plan_id=tr.plan_id,plan_version=1,state='approved',reception=reception,approval=approval)
re=m.Reassessment(context=ctx,plan_id=tr.plan_id,plan_version=1,reason_code='STALE_DATA',trigger_ref='LOCAL-CLOSURE-01',targets=['H2','H3','H4'])
models={'h1_input':i,'h1_output':req,'h2_input':hi,'h2_output':snap,'h3_candidate_input':ci,'h3_candidates':cs,'h4_route_output':rs,'h3_ranking_input':ri,'h3_output':rec,'h4_transport_input':tr,'h4_transport_output':result,'h5_input':pi,'h5_output':pr,'h5_reassessment':re}
for name,obj in models.items():
 (ROOT/'contracts/examples'/f'{name}.json').write_text(obj.model_dump_json(indent=2),encoding='utf-8')
 (ROOT/'contracts'/f'{name}.schema.json').write_text(json.dumps(type(obj).model_json_schema(),indent=2),encoding='utf-8')
assert m.approval_gate(pi)
print(f'{len(models)} internal examples and JSON schemas created')
