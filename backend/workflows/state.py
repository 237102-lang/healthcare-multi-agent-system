"""Shared JSON-serializable state proposal for LangGraph. No graph execution yet."""
from typing import Any
from typing_extensions import TypedDict, NotRequired
class HealthcareState(TypedDict):
    context: dict[str,Any]
    incident: NotRequired[dict[str,Any]]
    medical_requirements: NotRequired[dict[str,Any]] # H1
    ranking_inputs: NotRequired[dict[str,Any]] # orchestrator reads current H2 DB snapshots
    candidates: NotRequired[dict[str,Any]] # H3
    route_options: NotRequired[dict[str,Any]] # H4
    recommendation: NotRequired[dict[str,Any]] # H3
    transport_request: NotRequired[dict[str,Any]] # orchestrator chooses one leg + allocates plan/version
    transport_result: NotRequired[dict[str,Any]] # H4
    preparation_result: NotRequired[dict[str,Any]] # H5
    reassessment: NotRequired[dict[str,Any]] # H5
    workflow_status: NotRequired[str]
    blocked_at: NotRequired[str | None]
# Each node validates its input with internal.py and returns only its owned keys,
# model_dump(mode='json'). Orchestrator must clear stale dependent keys on replan.
# H2 runs independently; refresh snapshot on demand. Never store secrets in state.
