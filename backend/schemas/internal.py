"""Proposed Healthcare internal v1.0 contracts. NOT Hub v3.0 envelopes."""
from typing import Annotated, Literal, Self
from datetime import datetime, timedelta
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictBool, AwareDatetime, UUID4, model_validator, StringConstraints

Str = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Count = Annotated[StrictInt, Field(ge=0)]
Positive = Annotated[StrictInt, Field(gt=0)]
Number = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Ratio = Annotated[Number, Field(le=1)]
Time = AwareDatetime
Readiness = Literal['ready','unavailable','uncertain']
Supply = Literal['available','limited','unavailable','unknown']
Backup = Literal['available','unavailable','unknown']
Reason = Literal['INVALID_INPUT','NO_ROUTE','STALE_DATA','SERVICE_UNAVAILABLE','CONFLICT','APPROVAL_REQUIRED','REJECTED','TIMEOUT','INSUFFICIENT_CAPACITY']
class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', validate_assignment=True)
class Point(Model):
    lat: Annotated[float, Field(strict=True,ge=-90,le=90,allow_inf_nan=False)]
    lon: Annotated[float, Field(strict=True,ge=-180,le=180,allow_inf_nan=False)]
class Evidence(Model):
    source_ref: Str
    observed_at: Time
    valid_until: Time
    @model_validator(mode='after')
    def time_order(self)->Self:
        if self.valid_until < self.observed_at: raise ValueError('invalid evidence window')
        return self
    def fresh(self, now:datetime)->bool:
        return self.observed_at <= now < self.valid_until
class Context(Model):
    internal_schema_version: Literal['1.0']='1.0'
    incident_id: Str
    correlation_id: UUID4
    scenario_id: Str
    test_clock: Time
    simulated: Literal[True]=True
class Incident(Model):
    context: Context
    location: Point
    category: Str
    observed_at: Time
    source_kind: Str
    reliability: Ratio
    patient_count: Count
    critical_count: Count
    care_needs: list[Str]
    source_ref: Str # local professional record reference, not extra wire payload field
    report_text: Str|None=None
    @model_validator(mode='after')
    def check(self)->Self:
        if self.critical_count>self.patient_count: raise ValueError('critical count exceeds patient count')
        if self.observed_at>self.context.test_clock+timedelta(minutes=5): raise ValueError('future observation')
        return self
class MedicalRequirements(Model):
    context: Context
    location: Point
    patient_count: Count
    critical_count: Count
    care_needs: list[Str]
    assessment_state: Literal['structured','needs_review']
    source_ref: Str
    review_reasons: list[Str]=Field(default_factory=list)
    @model_validator(mode='after')
    def check(self)->Self:
        if self.critical_count>self.patient_count: raise ValueError('critical count exceeds patient count')
        if self.assessment_state=='structured' and (not self.patient_count or not self.care_needs or self.review_reasons): raise ValueError('structured requires explicit needs and positive count')
        if self.assessment_state=='needs_review' and not self.review_reasons: raise ValueError('review reason required')
        return self
class Resource(Evidence):
    resource_type: Str # use exact hospital_resources.resource_type
    total: Count
    available: Count
    @model_validator(mode='after')
    def check(self)->Self:
        if self.available>self.total: raise ValueError('capacity exceeds total')
        return self
class Service(Evidence):
    care_need: Str # explicit local evidence, no inference from bed counts
    readiness: Readiness
class Power(Evidence):
    supply_state: Supply
    backup_state: Backup
    available_kw: Number|None # required nullable, unknown is not zero
class HospitalInput(Model):
    facility_id: Str
    location: Point
    facility_group: Str
    critical_kw: Number
    resources: list[Resource]
    services: list[Service]
    power: Power
    test_clock: Time
    simulated: Literal[True]=True
    @model_validator(mode='after')
    def unique(self)->Self:
        if len({r.resource_type for r in self.resources})!=len(self.resources): raise ValueError('duplicate resource')
        if len({s.care_need for s in self.services})!=len(self.services): raise ValueError('duplicate service')
        return self
class Forecast(Model):
    predicted_at: Time
    horizon_minutes: Positive
    occupancy_rate: Ratio
    model_ref: Str
class HospitalSnapshot(HospitalInput):
    snapshot_version: Positive
    readiness: Readiness
    forecast: Forecast|None=None
    alerts: list[Str]=Field(default_factory=list)
    @model_validator(mode='after')
    def check_ready(self)->Self:
        if self.readiness=='ready' and (not self.power.fresh(self.test_clock) or (self.power.supply_state=='unavailable' and self.power.backup_state=='unknown')): raise ValueError('uncertain power cannot confirm readiness')
        return self
class Group(Model):
    group_id: Str
    patient_count: Positive
    care_needs: list[Str]=Field(min_length=1)
    resource_demand: dict[Str,Positive] # total per group, not per patient
    source_ref: Str
class CandidateInput(Model):
    requirements: MedicalRequirements
    snapshots: list[HospitalSnapshot]
    groups: list[Group]=Field(default_factory=list)
    now: Time
    @model_validator(mode='after')
    def check(self)->Self:
        if len({s.facility_id for s in self.snapshots})!=len(self.snapshots): raise ValueError('duplicate facility')
        if self.groups and (sum(g.patient_count for g in self.groups)!=self.requirements.patient_count or len({g.group_id for g in self.groups})!=len(self.groups) or set().union(*(set(g.care_needs) for g in self.groups))!=set(self.requirements.care_needs)): raise ValueError('group mismatch')
        return self
class Candidate(Model):
    facility_id: Str
    location: Point
    snapshot_version: Positive
class Exclusion(Model):
    facility_id: Str
    reason: Str
class CandidateSet(Model):
    context: Context
    origin: Point
    candidates: list[Candidate]
    exclusions: list[Exclusion]=Field(default_factory=list)
class Route(Model):
    facility_id: Str
    route_id: Str
    geometry: list[Point]=Field(min_length=2) # internal points; adapter maps GeoJSON [lon,lat]
    eta_s: Count
    road_state_version: Count
    valid_until: Time
    source_ref: Str # completed task message id
class RouteFailure(Model):
    facility_id: Str
    reason_code: Reason
class RouteSet(Model):
    context: Context
    routes: list[Route]
    failures: list[RouteFailure]=Field(default_factory=list)
class RankingInput(Model):
    inputs: CandidateInput
    candidates: CandidateSet
    routes: RouteSet
    current_road_state_version: Count
    @model_validator(mode='after')
    def check(self)->Self:
        c=self.inputs.requirements.context
        if c!=self.candidates.context or c!=self.routes.context: raise ValueError('workflow mismatch')
        if any(r.facility_id not in {x.facility_id for x in self.candidates.candidates} for r in self.routes.routes): raise ValueError('route outside candidate set')
        return self
class RankedHospital(Model):
    facility_id: Str
    route_id: Str
    snapshot_version: Positive
    score: Ratio
    rank: Positive
    reason: Str
class Allocation(Model):
    facility_id: Str
    group_ids: list[Str]=Field(default_factory=list)
    assigned_patients: Positive
    resource_demand: dict[Str,Positive]=Field(default_factory=dict)
class Recommendation(Model):
    context: Context
    decision_state: Literal['proposed','hold']
    patient_count: Count
    ranked_hospitals: list[RankedHospital]
    allocations: list[Allocation]
    unassigned_patients: Count
    exclusions: list[Exclusion]=Field(default_factory=list)
    reason: Str
    @model_validator(mode='after')
    def check(self)->Self:
        if sum(a.assigned_patients for a in self.allocations)+self.unassigned_patients!=self.patient_count: raise ValueError('allocation count mismatch')
        if self.decision_state=='proposed' and not self.ranked_hospitals: raise ValueError('no ranked facility')
        if self.decision_state=='hold' and self.allocations: raise ValueError('hold cannot allocate')
        if any(a.facility_id not in {r.facility_id for r in self.ranked_hospitals} for a in self.allocations): raise ValueError('allocation outside ranking')
        groups=[g for a in self.allocations for g in a.group_ids]
        if len(set(groups))!=len(groups): raise ValueError('duplicate group allocation')
        return self
class PlanKey(Model):
    context: Context
    plan_id: Str
    plan_version: Positive
class TransportRequest(PlanKey):
    facility_id: Str
    patient_count: Positive
    care_needs: list[Str]=Field(min_length=1)
    snapshot_version: Positive
    resource_demand: dict[Str,Positive]=Field(min_length=1)
    route: Route
    @model_validator(mode='after')
    def check(self)->Self:
        if self.facility_id!=self.route.facility_id or self.route.valid_until<=self.context.test_clock: raise ValueError('wrong or stale route')
        return self
class Reservation(Model):
    reservation_id: Str
    resource_id: Str
    expires_at: Time
    source_ref: Str
    capacity_patients: Positive # local mock / partner-agreed capacity evidence, not Hub result field
    capacity_source_ref: Str
class TransportPlan(TransportRequest):
    reservation: Reservation
    valid_until: Time
    @model_validator(mode='after')
    def check_expiry(self)->Self:
        if self.reservation.capacity_patients<self.patient_count: raise ValueError('insufficient transport capacity')
        if not self.context.test_clock < self.valid_until <= min(self.route.valid_until,self.reservation.expires_at): raise ValueError('invalid plan expiry')
        return self
class TransportResult(PlanKey):
    state: Literal['planned','hold']
    plan: TransportPlan|None=None
    reason_code: Reason|None=None
    @model_validator(mode='after')
    def check(self)->Self:
        if self.state=='planned':
            if not self.plan or self.reason_code or (self.plan.context,self.plan.plan_id,self.plan.plan_version)!=(self.context,self.plan_id,self.plan_version): raise ValueError('invalid planned result')
        elif self.plan or not self.reason_code: raise ValueError('hold requires reason only')
        return self
class Reception(Evidence):
    incident_id: Str
    facility_id: Str
    plan_id: Str
    plan_version: Positive
    response_id: Str
    status: Literal['confirmed','partial','rejected','uncertain']
    confirmed_needs: list[Str]
    confirmed_patient_count: Count|None=None # must be known before approval
    response_text: Str|None=None
class Approval(Model):
    plan_id: Str
    plan_version: Positive
    incident_id: Str
    facility_id: Str
    response_id: Str
    approval_ref: Str
    approved: StrictBool
    approved_at: Time
    valid_until: Time
    @model_validator(mode='after')
    def check(self)->Self:
        if self.valid_until<self.approved_at: raise ValueError('invalid approval window')
        return self
class PreparationInput(Model):
    plan: TransportPlan
    reception: Reception
    approval: Approval|None=None
    current_snapshot: HospitalSnapshot
    current_road_state_version: Count
    now: Time
class DispatchResult(Model):
    dispatch_id: Str
    resource_id: Str
    dispatched_at: Time
    source_ref: Str
class Handover(Model):
    plan_id: Str
    plan_version: Positive
    incident_id: Str
    facility_id: Str
    dispatch_id: Str
    completed_at: Time
    source_ref: Str
class PreparationResult(PlanKey):
    state: Literal['hold','awaiting_approval','approved','dispatch_requested','dispatched','handed_over','invalidated']
    reception: Reception|None=None
    approval: Approval|None=None
    dispatch: DispatchResult|None=None
    handover: Handover|None=None
    reason_code: Reason|None=None
    @model_validator(mode='after')
    def check(self)->Self:
        for obj in (self.reception,self.approval,self.handover):
            if obj and (obj.plan_id,obj.plan_version,obj.incident_id)!=(self.plan_id,self.plan_version,self.context.incident_id): raise ValueError('version or incident mismatch')
        if self.state in ('approved','dispatch_requested','dispatched','handed_over'):
            if not self.reception or self.reception.status!='confirmed' or not self.approval or not self.approval.approved or self.approval.response_id!=self.reception.response_id or self.approval.facility_id!=self.reception.facility_id: raise ValueError('matching approval required')
        if self.state in ('dispatched','handed_over') and not self.dispatch: raise ValueError('completed dispatch required')
        if self.state=='handed_over' and (not self.handover or self.handover.dispatch_id!=self.dispatch.dispatch_id or self.handover.completed_at<self.dispatch.dispatched_at or self.handover.facility_id!=self.reception.facility_id): raise ValueError('invalid handover')
        if self.state in ('hold','invalidated') and not self.reason_code: raise ValueError('reason required')
        return self
class Reassessment(PlanKey):
    reason_code: Reason
    trigger_ref: Str
    targets: list[Literal['H2','H3','H4']]=Field(min_length=1)

# Deterministic gate example; H5 still must reconcile C4 reservation and route evidence
# immediately before dispatch. No external requests or approvals are created here.
def approval_gate(x:PreparationInput)->bool:
    p,r,a,s,n=x.plan,x.reception,x.approval,x.current_snapshot,x.now
    if not a or not a.approved: return False
    key=(p.plan_id,p.plan_version,p.context.incident_id,p.facility_id)
    services={q.care_need for q in s.services if q.readiness=='ready' and q.fresh(n)}
    available={q.resource_type:q.available for q in s.resources if q.fresh(n)}
    return (all(available.get(k,0)>=v for k,v in p.resource_demand.items())
        and (r.plan_id,r.plan_version,r.incident_id,r.facility_id)==key
        and (a.plan_id,a.plan_version,a.incident_id,a.facility_id)==key
        and a.response_id==r.response_id and r.status=='confirmed'
        and r.confirmed_patient_count is not None and r.confirmed_patient_count>=p.patient_count
        and set(p.care_needs)<=set(r.confirmed_needs) and set(p.care_needs)<=services
        and s.facility_id==p.facility_id and s.snapshot_version==p.snapshot_version and s.readiness=='ready'
        and s.power.fresh(n) and not(s.power.supply_state=='unavailable' and s.power.backup_state=='unknown')
        and r.fresh(n) and r.observed_at<=a.approved_at<=n<a.valid_until
        and n<p.valid_until and p.route.road_state_version==x.current_road_state_version)
