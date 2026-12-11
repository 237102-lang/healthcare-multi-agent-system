"""Task 1 orchestration scaffold. No agent implementations or external side effects.

Coordinator injects reviewed mock-only functions and input builders. H2 remains
an independent worker; the read_snapshots builder supplies CandidateInput.
"""
from dataclasses import dataclass
from pathlib import Path
from importlib.util import find_spec
from typing import Callable
from backend.schemas.internal import (
    Incident, MedicalRequirements, CandidateInput, CandidateSet, RouteSet,
    RankingInput, Recommendation, TransportRequest, TransportResult,
    PreparationInput, PreparationResult, Context, approval_gate,
)
from backend.workflows.state import HealthcareState

@dataclass(frozen=True)
class Stage:
    name: str
    owner: str
    output: str
    input_model: type
    output_model: type

STAGES = (
    Stage('assess', 'H1', 'medical_requirements', Incident, MedicalRequirements),
    Stage('select_candidates', 'H3', 'candidates', CandidateInput, CandidateSet),
    Stage('fetch_routes', 'H4', 'route_options', CandidateSet, RouteSet),
    Stage('rank_hospitals', 'H3', 'recommendation', RankingInput, Recommendation),
    Stage('reserve_transport', 'H4', 'transport_result', TransportRequest, TransportResult),
    Stage('prepare', 'H5', 'preparation_result', PreparationInput, PreparationResult),
)
AGENT_FILES = {'H1':'h1_intake.py','H2':'h2_monitoring.py','H3':'h3_recommendation.py','H4':'h4_ambulance.py','H5':'h5_handover.py'}

@dataclass(frozen=True)
class Binding:
    build_input: Callable
    run: Callable


def workflow_status():
    root = Path(__file__).resolve().parents[1] / 'agents'
    return {'mode':'scaffold','simulated':True,'langgraph_installed':find_spec('langgraph') is not None,
            'agent_files':{k:(root/v).is_file() for k,v in AGENT_FILES.items()},
            'agents_bound':False, 'h2':'independent_worker',
            'stages':[{'stage':s.name,'owner':s.owner,'output':s.output} for s in STAGES],
            'external_sending':False}


def make_node(stage, binding):
    def node(state):
        if binding is None:
            return {'workflow_status':'waiting_for_agent','blocked_at':stage.name}
        context = Context.model_validate(state['context'])
        inp = stage.input_model.model_validate(binding.build_input(state))
        input_context = getattr(inp,'context', None)
        if isinstance(inp,CandidateInput): input_context = inp.requirements.context
        if isinstance(inp,RankingInput): input_context = inp.inputs.requirements.context
        if isinstance(inp,PreparationInput): input_context = inp.plan.context
        if input_context != context:
            raise ValueError('Input context mismatch')
        out = stage.output_model.model_validate(binding.run(inp))
        if out.context != context:
            raise ValueError('Output context mismatch')
        if isinstance(out,TransportResult) and (out.plan_id,out.plan_version)!=(inp.plan_id,inp.plan_version):
            raise ValueError('Transport plan version mismatch')
        if isinstance(out,PreparationResult):
            if (out.plan_id,out.plan_version)!=(inp.plan.plan_id,inp.plan.plan_version):
                raise ValueError('Preparation plan version mismatch')
            if out.state in ('dispatch_requested','dispatched','handed_over'):
                raise ValueError('Foundation workflow cannot dispatch or hand over')
            if out.state=='approved' and not approval_gate(inp):
                raise ValueError('Approval gate failed')
        hold = (getattr(out,'assessment_state',None)=='needs_review' or
                isinstance(out,CandidateSet) and not out.candidates or
                isinstance(out,RouteSet) and not out.routes or
                getattr(out,'decision_state',None)=='hold' or
                getattr(out,'state',None) in ('hold','invalidated','awaiting_approval'))
        return {stage.output:out.model_dump(mode='json'),
                'workflow_status':'hold' if hold else ('review_complete' if stage.name=='prepare' else 'running'),
                'blocked_at':stage.name if hold else None}
    return node


def build_graph(bindings=None):
    """Compile with explicit bindings; missing nodes stop. No default fake agents."""
    from langgraph.graph import StateGraph, START, END
    bindings = bindings or {}
    if set(bindings)-{s.name for s in STAGES}:
        raise ValueError('Unknown stage binding')
    graph = StateGraph(HealthcareState)
    for stage in STAGES:
        graph.add_node(stage.name,make_node(stage,bindings.get(stage.name)))
    graph.add_edge(START,STAGES[0].name)
    for stage,next_stage in zip(STAGES,STAGES[1:]):
        graph.add_conditional_edges(stage.name,lambda state: 'continue' if state.get('workflow_status')=='running' else 'stop',{'continue':next_stage.name,'stop':END})
    graph.add_edge(STAGES[-1].name,END)
    return graph.compile()
