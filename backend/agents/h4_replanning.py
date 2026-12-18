"""Synthetic road-change review for the shared coordinator; no external actions."""
from datetime import datetime

from backend.agents.h4_intelligence import compare_routes
from backend.hub_adapter import validate_message
from backend.schemas.internal import CandidateSet, Reassessment, RouteSet, TransportPlan


def review_road_change(plan: TransportPlan, event: dict, now: datetime, *,
                       candidates: CandidateSet | None = None,
                       evidence: RouteSet | None = None) -> dict:
    """Propose reassessment and compare fresh provider alternatives, when supplied."""
    plan = TransportPlan.model_validate(TransportPlan.model_validate(plan).model_dump())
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
    effective_from = datetime.fromisoformat(payload["effective_from"])
    expiry = datetime.fromisoformat(payload["effective_until"]) if "effective_until" in payload else None
    if expiry is not None and expiry <= effective_from:
        raise ValueError("Invalid road event validity window")
    if max(datetime.fromisoformat(event["timestamp"]), effective_from) > now:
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
    if expiry is not None and expiry <= now:
        # An expired closure is not proof of the present road state or reopening.
        report["reason"] = "EXPIRED_ROAD_EVENT"
        return report
    if candidates is not None:
        candidates = CandidateSet.model_validate(candidates)
        if candidates.context != context:
            raise ValueError("Candidates belong to another context")
        report["route_comparison"] = compare_routes(candidates, evidence, version, now)
    return report


def review_transport_change(plan: TransportPlan, fleet, road_version: int, now: datetime, *,
                            candidates: CandidateSet | None = None,
                            evidence: RouteSet | None = None) -> dict:
    """Evaluate the existing reservation and propose a replacement, never reserve."""
    from backend.agents.h4_transport import FleetSnapshot, optimize_transport
    from backend.schemas.internal import Route, TransportRequest

    plan = TransportPlan.model_validate(TransportPlan.model_validate(plan).model_dump())
    fleet = FleetSnapshot.model_validate(FleetSnapshot.model_validate(fleet).model_dump())
    if (fleet.context, fleet.plan_id, fleet.plan_version) != (
        plan.context, plan.plan_id, plan.plan_version
    ):
        raise ValueError("Fleet evidence belongs to another plan")
    if now.utcoffset() is None or now < plan.context.test_clock:
        raise ValueError("Invalid simulation clock")
    if type(road_version) is not int or road_version < plan.route.road_state_version:
        raise ValueError("Invalid or older road version")
    if (candidates is None) != (evidence is None):
        raise ValueError("Provide both candidates and route evidence")

    request = TransportRequest.model_validate(plan.model_dump(exclude={"reservation", "valid_until"}))
    current = optimize_transport(request, fleet, road_version, now)
    matching = next((o for o in current["alternatives"]
                     if o["resource_id"] == plan.reservation.resource_id), None)
    reasons = list(current["blocked"])
    if plan.valid_until <= now:
        reasons.append("EXPIRED_PLAN")
    if matching is None:
        reasons.append("RESERVED_AMBULANCE_NOT_ELIGIBLE")
    elif matching["capacity_patients"] != plan.reservation.capacity_patients:
        reasons.append("RESERVED_CAPACITY_CHANGED")
    report = {
        "simulated": True, "external_sending": False, "reservation_confirmed": False,
        "plan_id": plan.plan_id, "plan_version": plan.plan_version,
        "old_plan_usable": not reasons, "reasons": reasons,
        "current_transport": current, "route_comparison": None,
        "replacement_transport": None, "proposed_request": None,
        "proposed_resource_id": None, "state": "unchanged" if not reasons else "hold",
    }
    route = plan.route if plan.route.road_state_version == road_version and plan.route.valid_until > now else None
    if candidates is not None:
        if candidates.context != plan.context:
            raise ValueError("Candidates belong to another context")
        # H3 owns changes to the selected facility and hospital snapshot.
        same = [c for c in candidates.candidates if c.facility_id == plan.facility_id
                and c.snapshot_version == plan.snapshot_version
                and c.location == plan.route.geometry[-1]]
        if not same or candidates.origin != plan.route.geometry[0]:
            report.update(state="hold", old_plan_usable=False)
            reasons.append("H3_REVIEW_REQUIRED")
            return report
        comparison = compare_routes(candidates, evidence, road_version, now)
        report["route_comparison"] = comparison
        decision = next(d for d in comparison["decisions"] if d["facility_id"] == plan.facility_id)
        eligible_routes = [Route.model_validate(row) for row in decision["alternatives"]]
        if plan.route not in eligible_routes:
            reasons.append("CURRENT_ROUTE_NOT_ELIGIBLE")
        route = eligible_routes[0] if eligible_routes else None
    if not reasons:
        return report
    report.update(state="hold", old_plan_usable=False)
    if route is None:
        report["reasons"].append("NO_FRESH_ROUTE")
        return report

    request = TransportRequest.model_validate({**request.model_dump(), "route": route.model_dump()})
    replacement = optimize_transport(request, fleet, road_version, now)
    report["replacement_transport"] = replacement
    if replacement["state"] != "proposed":
        report["reasons"].append("NO_ELIGIBLE_TRANSPORT")
        return report
    # This is a proposal for the coordinator, not a confirmed version or booking.
    proposal = TransportRequest.model_validate({**request.model_dump(), "plan_version": plan.plan_version + 1})
    report.update(state="proposed", proposed_request=proposal.model_dump(mode="json"),
                  proposed_resource_id=replacement["selected_resource_id"])
    return report
