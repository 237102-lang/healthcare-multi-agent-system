"""Synthetic road-change review for the shared coordinator; no external actions."""
from datetime import datetime

from backend.agents.h4_intelligence import compare_routes
from backend.hub_adapter import validate_message
from backend.schemas.internal import CandidateSet, Reassessment, RouteSet, TransportPlan


def review_road_change(plan: TransportPlan, event: dict, now: datetime, *,
                       candidates: CandidateSet | None = None,
                       evidence: RouteSet | None = None) -> dict:
    """Propose reassessment and compare fresh provider alternatives, when supplied."""
    plan = TransportPlan.model_validate(plan)
    kind = validate_message(event)
    if now.utcoffset() is None or now < plan.context.test_clock:
        raise ValueError("Invalid simulation clock")
    if (candidates is None) != (evidence is None):
        raise ValueError("Provide both candidates and route evidence")

    report = {"simulated": True, "state": "ignored", "reason": None,
              "plan_id": plan.plan_id, "plan_version": plan.plan_version,
              "reassessment_request": None, "route_comparison": None}
    if kind not in ("transportation.road.closed", "transportation.road.reopened"):
        return {**report, "reason": "NOT_ROAD_CHANGE"}
    context = plan.context
    if (event.get("incident_id"), event["correlation_id"], event["scenario_id"]) != (
        context.incident_id, str(context.correlation_id), context.scenario_id
    ):
        return {**report, "reason": "OTHER_CONTEXT"}
    payload = event["payload"]
    if max(datetime.fromisoformat(event["timestamp"]),
           datetime.fromisoformat(payload["effective_from"])) > now:
        return {**report, "reason": "FUTURE_EVENT"}
    version = payload["road_state_version"]
    if version <= plan.route.road_state_version:
        return {**report, "reason": "NO_NEW_ROAD_VERSION"}

    # A newer version requires review; segment-level impact is not known here.
    request = Reassessment(context=context, plan_id=plan.plan_id,
                           plan_version=plan.plan_version, reason_code="STALE_DATA",
                           trigger_ref=event["message_id"], targets=["H3", "H4"])
    report.update(state="needs_reassessment", reason="ROAD_VERSION_CHANGED",
                  road_state_version=version, old_plan_usable=False,
                  reassessment_request=request.model_dump(mode="json"))
    if candidates is not None:
        candidates = CandidateSet.model_validate(candidates)
        if candidates.context != context:
            raise ValueError("Candidates belong to another context")
        report["route_comparison"] = compare_routes(candidates, evidence, version, now)
    return report
