"""Local synthetic H4 API for the existing shared healthcare application."""
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime

from backend.agents.h4_ambulance import fetch_routes, reserve_transport
from backend.agents.h4_intelligence import compare_routes
from backend.agents.h4_replanning import review_road_change
from backend.agents.h4_transport import FleetSnapshot, optimize_transport
from backend.schemas.internal import CandidateSet, Count, Model, RouteSet, TransportPlan, TransportRequest

router = APIRouter(prefix="/h4", tags=["H4 Ambulance Planning"])
EXAMPLES = Path(__file__).resolve().parents[1] / "contracts" / "examples"
SCENARIOS = ("normal", "stale_road", "insufficient_capacity")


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


@router.get("/status")
def status():
    return {"agent": "H4", "simulated": True, "mode": "local_mock",
            "workflow_connected": False, "external_sending": False,
            "scenarios": list(SCENARIOS)}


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

            actual = (result["state"], result["reason_code"])
            correct += int(actual == expected[scenario])

        rows.append({
            "scenario": scenario,
            "runs": 10,
            "correct": correct,
            "mean_ms": round(mean(times), 3),
            "median_ms": round(median(times), 3),
            "min_ms": round(min(times), 3),
            "max_ms": round(max(times), 3),
        })

    return {
        "simulated": True,
        "external_sending": False,
        "total_runs": 30,
        "correct": sum(r["correct"] for r in rows),
        "rows": rows,
    }
