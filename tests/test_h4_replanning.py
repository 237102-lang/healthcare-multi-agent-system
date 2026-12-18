import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

import pytest

from backend.agents.h4_replanning import review_road_change
from backend.schemas.internal import CandidateSet, Context, Reassessment, RouteSet, TransportPlan

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def scenario():
    plan = TransportPlan.model_validate(json.loads((ROOT / "contracts/examples/h4_transport_output.json").read_text())["plan"])
    closed, reopened = json.loads((ROOT / "mock_integrations/road_events.json").read_text())
    # Explicit synthetic scenario: bind the sample plan to the road-event context.
    context = Context.model_validate({**plan.context.model_dump(), "incident_id": closed["incident_id"],
        "correlation_id": closed["correlation_id"], "scenario_id": closed["scenario_id"]})
    plan = TransportPlan.model_validate({**plan.model_dump(), "context": context.model_dump(mode="json")})
    candidates = CandidateSet(context=plan.context, origin=plan.route.geometry[0], candidates=[{
        "facility_id": plan.facility_id, "location": plan.route.geometry[-1],
        "snapshot_version": plan.snapshot_version}])
    fresh = plan.route.model_copy(update={"route_id": "SYNTHETIC-NEW", "road_state_version": 2,
                                         "eta_s": 420, "source_ref": "SYNTHETIC-NEW-EVIDENCE"})
    evidence = RouteSet(context=plan.context, routes=[plan.route, fresh])
    return plan, closed, reopened, candidates, evidence


def test_new_version_requests_review(scenario):
    plan, closed, _, _, _ = scenario
    report = review_road_change(plan, closed, plan.context.test_clock)
    request = Reassessment.model_validate(report["reassessment_request"])
    assert report["state"] == "needs_reassessment" and report["old_plan_usable"] is False
    assert request.plan_version == plan.plan_version and request.targets == ["H3", "H4"]
    assert request.trigger_ref == closed["message_id"]
    assert report["route_comparison"] is None


def test_replan_compares_fresh_alternative(scenario):
    plan, closed, _, candidates, evidence = scenario
    report = review_road_change(plan, closed, plan.context.test_clock, candidates=candidates, evidence=evidence)
    comparison = report["route_comparison"]
    assert comparison["decisions"][0]["selected_route_id"] == "SYNTHETIC-NEW"
    assert "STALE_ROAD_VERSION" in comparison["excluded"][0]["reasons"]
    assert report["old_plan_usable"] is False


def test_reopening_requires_newer_evidence(scenario):
    plan, _, reopened, candidates, evidence = scenario
    report = review_road_change(plan, reopened, plan.context.test_clock, candidates=candidates, evidence=evidence)
    assert report["road_state_version"] == 3
    assert report["route_comparison"]["state"] == "hold"


def test_other_context_ignored(scenario):
    plan, closed, _, _, _ = scenario
    event = {**closed, "incident_id": "OTHER"}
    assert review_road_change(plan, event, plan.context.test_clock)["reason"] == "OTHER_CONTEXT"


def test_old_version_ignored(scenario):
    plan, closed, _, _, _ = scenario
    event = deepcopy(closed)
    event["payload"]["road_state_version"] = 1
    assert review_road_change(plan, event, plan.context.test_clock)["reason"] == "NO_NEW_ROAD_VERSION"


def test_future_event_ignored(scenario):
    plan, closed, _, _, _ = scenario
    event = deepcopy(closed)
    event["payload"]["effective_from"] = (plan.context.test_clock + timedelta(minutes=1)).isoformat()
    assert review_road_change(plan, event, plan.context.test_clock)["reason"] == "FUTURE_EVENT"


def test_expired_alternatives_hold(scenario):
    plan, _, reopened, candidates, evidence = scenario
    report = review_road_change(plan, reopened, plan.valid_until, candidates=candidates, evidence=evidence)
    assert report["route_comparison"]["state"] == "hold"


def test_incomplete_evidence_rejected(scenario):
    plan, closed, _, candidates, _ = scenario
    with pytest.raises(ValueError, match="both"):
        review_road_change(plan, closed, plan.context.test_clock, candidates=candidates)
