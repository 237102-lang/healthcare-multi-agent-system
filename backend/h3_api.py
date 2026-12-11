"""H3 simulation laboratory; never calls Hub, reserves or dispatches."""
import json
from copy import deepcopy
from pathlib import Path
from typing import Literal
from time import perf_counter_ns
from statistics import median
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter
from backend.schemas.internal import CandidateInput, RankingInput, RouteSet
from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.agents.h3_optimizer import optimize_groups

router = APIRouter(prefix='/h3',tags=['H3 recommendation'])
ROOT=Path(__file__).resolve().parents[1]
Scenario=Literal['baseline','ranking','tradeoff','capacity_split','road_closed','power_failure']

@router.post('/candidates')
def candidates(data: CandidateInput):
    return select_candidates(data)

@router.post('/rank')
def rank(data: RankingInput):
    return rank_hospitals(data)


def scenario_input(scenario: Scenario):
    raw=json.loads((ROOT/'contracts/examples/h3_ranking_input.json').read_text(encoding='utf-8'))
    inp=raw['inputs']; routes=raw['routes']; s=inp['snapshots'][0]
    if scenario in ('ranking','tradeoff','capacity_split','road_closed'):
        alt=deepcopy(s); alt.update(facility_id='HOSP-LAB-02',location={'lat':31.54,'lon':35.11})
        inp['snapshots'].append(alt)
        route=deepcopy(routes['routes'][0]); route.update(facility_id=alt['facility_id'],route_id='LAB-ROUTE-02',eta_s=180)
        route['geometry'][-1]=alt['location']; routes['routes'].append(route)
        if scenario=='capacity_split':
            g=inp['groups'][0]; g.update(patient_count=1,resource_demand={'general_bed':1,'icu_bed':1,'operating_room':1})
            g2=deepcopy(g); g2['group_id']='GROUP-LAB-02'; inp['groups'].append(g2)
            for hospital in inp['snapshots']:
                next(r for r in hospital['resources'] if r['resource_type']=='icu_bed')['available']=1
        elif scenario=='road_closed':
            routes['failures']=[{'facility_id':alt['facility_id'],'reason_code':'NO_ROUTE'}]
        elif scenario=='tradeoff':
            # Fastest facility is ineligible due to missing ICU capacity.
            next(r for r in alt['resources'] if r['resource_type']=='icu_bed')['available']=0
    elif scenario=='power_failure':
        s['power'].update(supply_state='unknown',available_kw=None)
        s['readiness']='uncertain'
    return CandidateInput.model_validate(inp), RouteSet.model_validate(routes), raw['current_road_state_version']

class LabGroup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    patients: int = Field(ge=1, le=12)
    beds: int = Field(ge=1, le=60)
    icu: int = Field(ge=0, le=6)
    surgery: int = Field(ge=0, le=3)

class LabHospital(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    beds: int = Field(ge=0, le=60)
    icu: int = Field(ge=0, le=6)
    surgery: int = Field(ge=0, le=3)
    eta_minutes: int = Field(ge=1, le=120)
    power_confirmed: bool
    route_open: bool

class LabConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    groups: list[LabGroup] = Field(min_length=1, max_length=12)
    hospitals: list[LabHospital] = Field(min_length=2, max_length=2)


def custom_input(config: LabConfig):
    inp, routes, version = scenario_input('ranking')
    raw = inp.model_dump(mode='json')
    rr = routes.model_dump(mode='json')
    groups = []
    for i, g in enumerate(config.groups, 1):
        demand = {'general_bed': g.beds}
        needs = ['emergency_department']
        if g.icu:
            demand['icu_bed'] = g.icu
            needs.append('icu_bed')
        if g.surgery:
            demand['operating_room'] = g.surgery
            needs.append('emergency_surgery')
        groups.append(dict(group_id=f'GROUP-CUSTOM-{i:02d}', patient_count=g.patients,
                           care_needs=needs, resource_demand=demand, source_ref='CUSTOM-LAB-INPUT'))
    raw['groups'] = groups
    # Explicit synthetic requirements, not a diagnosis or a real H1 assessment.
    raw['requirements'].update(patient_count=sum(g.patients for g in config.groups),
        critical_count=0, care_needs=sorted({n for g in groups for n in g['care_needs']}),
        source_ref='CUSTOM-LAB-INPUT')
    for s, r, h in zip(raw['snapshots'], rr['routes'], config.hospitals):
        for item in s['resources']:
            cap = {'general_bed':h.beds,'icu_bed':h.icu,'operating_room':h.surgery}
            if item['resource_type'] in cap:
                item['available'] = cap[item['resource_type']]
        if not h.power_confirmed:
            s['power'].update(supply_state='unknown', available_kw=None)
            s['readiness']='uncertain'
        r['eta_s'] = h.eta_minutes * 60
        if not h.route_open:
            rr['failures'].append({'facility_id':s['facility_id'],'reason_code':'NO_ROUTE'})
    return CandidateInput.model_validate(raw), RouteSet.model_validate(rr), version


def evaluate(inp, routes, version, scenario):
    start=perf_counter_ns()
    selected=select_candidates(inp)
    filtered_at=perf_counter_ns()
    ids={c.facility_id for c in selected.candidates}
    filtered=routes.model_copy(update={'routes':[r for r in routes.routes if r.facility_id in ids],
                                     'failures':[f for f in routes.failures if f.facility_id in ids]})
    result=rank_hospitals(RankingInput(inputs=inp,candidates=selected,routes=filtered,current_road_state_version=version))
    ranked_at=perf_counter_ns()
    experiment=optimize_groups(inp,routes,version)
    end=perf_counter_ns()
    return {'scenario':scenario,'simulated':True,'sent_to_hub':False,
            'input_source':'custom synthetic laboratory inputs' if scenario=='custom' else 'synthetic H1/H2/H4 contract fixtures + labelled lab variants',
            'clock':inp.now,'patient_count':inp.requirements.patient_count,'facility_count':len(inp.snapshots),
            'eligibility':{'initial':len(selected.candidates),'final':len(result.ranked_hospitals),'evaluated':len(inp.snapshots)},
            'timing_ms':{'filter':(filtered_at-start)/1e6,'rank':(ranked_at-filtered_at)/1e6,
                         'optimize':(end-ranked_at)/1e6,'total':(end-start)/1e6},
            'candidates':selected,'recommendation':result,'optimization':experiment,
            'routes':routes,'groups':inp.groups}

@router.get('/status')
def status():
    return {'agent_id':'H3','implementation':'available','mode':'standalone_simulation',
            'workflow_connected':False,'simulated':True,'sent_to_hub':False}

@router.post('/demo/{scenario}')
def demo(scenario: Scenario):
    return evaluate(*scenario_input(scenario), scenario)

@router.post('/custom')
def custom(config: LabConfig):
    return evaluate(*custom_input(config), 'custom')

@router.post('/benchmark')
def benchmark():
    rows=[]
    for scenario in ('baseline','ranking','tradeoff','capacity_split','road_closed','power_failure'):
        inp,routes,version=scenario_input(scenario)
        runs=[evaluate(inp,routes,version,scenario) for _ in range(5)]
        last=runs[-1]; opt=last['optimization']
        rows.append({'scenario':scenario,'runs':5,'median_ms':median(r['timing_ms']['total'] for r in runs),
                     'min_ms':min(r['timing_ms']['total'] for r in runs),
                     'max_ms':max(r['timing_ms']['total'] for r in runs),
                     'assigned':last['patient_count']-opt['unassigned_patients'],'patients':last['patient_count'],
                     'nodes':opt['nodes'],'optimal':opt['optimal']})
    return {'simulated':True,'sent_to_hub':False,'rows':rows,
            'scope':'Five repetitions per preset; in-process filter/rank/optimization only, excludes HTTP and fixture loading.'}
