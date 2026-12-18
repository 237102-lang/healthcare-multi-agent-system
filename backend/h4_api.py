"""Local synthetic H4 API for the existing shared healthcare application."""
from pathlib import Path
from typing import Annotated, Literal
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, Field, StrictBool, StrictInt

from backend.agents.h4_ambulance import fetch_routes, reserve_transport
from backend.agents.h4_intelligence import compare_routes
from backend.agents.h4_replanning import review_road_change, review_transport_change
from backend.agents.h4_transport import FleetOption, FleetSnapshot, optimize_transport
from backend.schemas.internal import (Candidate, CandidateSet, Context, Count, Model, Point,
                                      Route, RouteSet, TransportPlan, TransportRequest)

router = APIRouter(prefix="/h4", tags=["H4 Ambulance Planning"])
EXAMPLES = Path(__file__).resolve().parents[1] / "contracts" / "examples"
SCENARIOS = ("normal", "stale_road", "insufficient_capacity")
Seconds = Annotated[StrictInt, Field(ge=0, le=86400)]
Version = Annotated[StrictInt, Field(ge=0, le=1000000)]
Capacity = Annotated[StrictInt, Field(ge=1, le=1000)]


class RouteInput(Model):
    candidates: CandidateSet
    evidence: RouteSet
    road_state_version: Count
    now: AwareDatetime


class FleetInput(Model):
    request: TransportRequest
    fleet: FleetSnapshot
    road_state_version: Count
    now: AwareDatetime


class RoadChangeInput(Model):
    plan: TransportPlan
    event: dict
    now: AwareDatetime
    candidates: CandidateSet | None = None
    evidence: RouteSet | None = None


class TransportChangeInput(Model):
    plan: TransportPlan
    fleet: FleetSnapshot
    road_state_version: Count
    now: AwareDatetime
    candidates: CandidateSet | None = None
    evidence: RouteSet | None = None


@router.post("/replan/transport")
def transport_replan(data: TransportChangeInput):
    try:
        return review_transport_change(data.plan, data.fleet, data.road_state_version, data.now,
                                       candidates=data.candidates, evidence=data.evidence)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/status")
def status():
    return {"agent": "H4", "simulated": True, "mode": "local_mock",
            "workflow_connected": False, "external_sending": False,
            "scenarios": list(SCENARIOS), "custom_scenario": True}


@router.get("/demo/{scenario}")
def demo(scenario: Literal["normal", "stale_road", "insufficient_capacity"]):
    """Run the actual H4 functions with fixed synthetic fixture inputs."""
    try:
        candidates = CandidateSet.model_validate_json(
            (EXAMPLES / "h3_candidates.json").read_text(encoding="utf-8"))
        request = TransportRequest.model_validate_json(
            (EXAMPLES / "h4_transport_input.json").read_text(encoding="utf-8"))
        if candidates.context != request.context:
            raise ValueError("Fixture context mismatch")
        version = request.route.road_state_version + int(scenario == "stale_road")
        now = candidates.context.test_clock
        evidence = fetch_routes(candidates)
        comparison = compare_routes(candidates, evidence, version, now)
        routes = fetch_routes(candidates, current_road_state_version=version)
        result = None
        if scenario == "insufficient_capacity":
            # Synthetic stress case only; do not change any shared fixture.
            request.patient_count = 3
        selected = next((r for r in routes.routes if r.facility_id == request.facility_id), None)
        if selected is not None:
            request.route = selected
            result = reserve_transport(request, current_road_state_version=version)
        reason = (result.reason_code if result else next(
            (f.reason_code for f in routes.failures if f.facility_id == request.facility_id), "NO_ROUTE"))
        return {"scenario": scenario, "simulated": True, "external_sending": False,
                "state": result.state if result else "hold", "reason_code": reason,
                "road_state_version": version, "patient_count": request.patient_count,
                "route_comparison": comparison, "route_set": routes.model_dump(mode="json"),
                "transport_result": result.model_dump(mode="json") if result else None}
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Synthetic H4 fixture unavailable or invalid") from None


@router.post("/routes/compare")
def routes_compare(data: RouteInput):
    try:
        return compare_routes(data.candidates, data.evidence, data.road_state_version, data.now)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/transport/compare")
def transport_compare(data: FleetInput):
    try:
        return optimize_transport(data.request, data.fleet, data.road_state_version, data.now)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/replan/review")
def replan_review(data: RoadChangeInput):
    try:
        return review_road_change(data.plan, data.event, data.now,
                                  candidates=data.candidates, evidence=data.evidence)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/benchmark")
def benchmark():
    from time import perf_counter
    from statistics import mean, median

    expected = {
        "normal": ("planned", None),
        "stale_road": ("hold", "STALE_DATA"),
        "insufficient_capacity": ("hold", "INSUFFICIENT_CAPACITY"),
    }
    rows = []
    for scenario in SCENARIOS:
        times = []
        correct = 0
        for _ in range(10):
            start = perf_counter()
            result = demo(scenario)
            times.append((perf_counter() - start) * 1000)
            correct += int((result["state"], result["reason_code"]) == expected[scenario])
        rows.append({"scenario": scenario, "runs": 10, "correct": correct,
                     "mean_ms": round(mean(times), 3), "median_ms": round(median(times), 3),
                     "min_ms": round(min(times), 3), "max_ms": round(max(times), 3)})
    return {"simulated": True, "external_sending": False, "total_runs": 30,
            "correct": sum(r["correct"] for r in rows), "rows": rows}


# Custom laboratory inputs describe one synthetic, already selected facility.
class CustomRoute(Model):
    eta_s: Seconds
    road_state_version: Version
    available: StrictBool
    fresh: StrictBool
    valid_for_s: Seconds = 600


class CustomAmbulance(Model):
    capacity_patients: Capacity | None
    pickup_eta_s: Seconds | None
    available: StrictBool | None
    fresh: StrictBool
    valid_for_s: Seconds = 600


class CustomScenario(Model):
    patient_count: Capacity
    road_state_version: Version
    fleet_road_state_version: Version | None = None
    routes: list[CustomRoute] = Field(max_length=30)
    ambulances: list[CustomAmbulance] = Field(max_length=30)
    simulated: Literal[True] = True


@router.post("/custom")
def custom(data: CustomScenario):
    """Evaluate caller-supplied synthetic evidence, never confirm a reservation."""
    now = datetime(2026, 12, 5, 8, 42, tzinfo=timezone.utc)
    context = Context(incident_id="INC-H4-CUSTOM", correlation_id=uuid4(),
                      scenario_id="SCN-H4-CUSTOM", test_clock=now)
    # Schematic points only, not a computed road network or actual locations.
    origin, destination = Point(lat=0.0, lon=0.0), Point(lat=0.0, lon=1.0)
    facility = Candidate(facility_id="FAC-CUSTOM", location=destination, snapshot_version=1)
    candidates = CandidateSet(context=context, origin=origin, candidates=[facility])
    routes, unavailable = [], []
    for i, row in enumerate(data.routes, 1):
        route_id = f"ROUTE-{i:02d}"
        if not row.available:
            unavailable.append({"facility_id": facility.facility_id,
                                "route_id": route_id, "reasons": ["ROUTE_UNAVAILABLE"]})
            continue
        routes.append(Route(facility_id=facility.facility_id, route_id=route_id,
                            geometry=[origin, destination], eta_s=row.eta_s,
                            road_state_version=row.road_state_version,
                            valid_until=now + timedelta(seconds=row.valid_for_s if row.fresh else 0),
                            source_ref=f"CUSTOM-{route_id}"))
    comparison = compare_routes(candidates, RouteSet(context=context, routes=routes),
                                data.road_state_version, now)
    comparison["excluded"].extend(unavailable)
    selected_id = comparison["decisions"][0]["selected_route_id"]
    selected = next((r for r in routes if r.route_id == selected_id), None)
    transport = None
    if selected is not None:
        # Nonclinical placeholders satisfy the shared request shape; the policy
        # below evaluates only synthetic count, route and fleet evidence.
        request = TransportRequest(context=context, plan_id="PLAN-H4-CUSTOM", plan_version=1,
                                   facility_id=facility.facility_id, patient_count=data.patient_count,
                                   care_needs=["simulation_only"], snapshot_version=1,
                                   resource_demand={"simulation_only": 1}, route=selected)
        options = [FleetOption(resource_id=f"AMB-{i:02d}", available=a.available,
                               capacity_patients=a.capacity_patients, pickup_eta_s=a.pickup_eta_s,
                               source_ref=f"CUSTOM-AMB-{i:02d}", observed_at=now-timedelta(minutes=1),
                               valid_until=now+timedelta(seconds=a.valid_for_s if a.fresh else 0))
                   for i, a in enumerate(data.ambulances, 1)]
        version = data.fleet_road_state_version
        fleet = FleetSnapshot(context=context, plan_id=request.plan_id, plan_version=1,
                              road_state_version=data.road_state_version if version is None else version,
                              options=options)
        transport = optimize_transport(request, fleet, data.road_state_version, now)
    best = transport["alternatives"][0] if transport and transport["alternatives"] else None
    return {"scenario": "custom", "simulated": True, "external_sending": False,
            "reservation_confirmed": False, "state": "proposed" if best else "hold",
            "reason_code": None if best else ("NO_ROUTE" if selected is None else "NO_ELIGIBLE_TRANSPORT"),
            "patient_count": data.patient_count, "road_state_version": data.road_state_version,
            "selected_route_id": selected_id, "selected_resource_id": best["resource_id"] if best else None,
            "total_eta_s": best["total_eta_s"] if best else None,
            "route_comparison": comparison, "transport_comparison": transport}
