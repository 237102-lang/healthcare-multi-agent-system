"""Regression tests for review findings; use synthetic data and a fixed clock."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from time import perf_counter

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agents.h4_ambulance import fetch_routes, reserve_transport
from backend.agents.h4_intelligence import compare_routes
from backend.agents.h4_provider import MockH4Provider, load_mock_data
from backend.agents.h4_replanning import review_road_change, review_transport_change
from backend.agents.h4_transport import FleetOption, FleetSnapshot, optimize_transport
from backend.h4_api import router
from backend.schemas.internal import CandidateSet, Context, Route, RouteSet, TransportRequest

ROOT = Path(__file__).resolve().parents[1]


def example(model, name):
    return model.model_validate_json((ROOT / "contracts/examples" / name).read_text(encoding="utf-8"))


@pytest.fixture
def req():
    return example(TransportRequest, "h4_transport_input.json")


@pytest.fixture
def routes():
    return (example(CandidateSet, "h3_candidates.json"),
            example(RouteSet, "h4_route_output.json"))


def option(req, resource_id="AMB-LOCAL-01", **changes):
    fields = dict(resource_id=resource_id, available=True, capacity_patients=2,
                  pickup_eta_s=120, source_ref="FLEET-TEST",
                  observed_at=req.context.test_clock, valid_until=req.route.valid_until)
    return FleetOption(**(fields | changes))


def fleet(req, *options, version=None):
    return FleetSnapshot(context=req.context, plan_id=req.plan_id, plan_version=req.plan_version,
                         road_state_version=req.route.road_state_version if version is None else version,
                         options=list(options))


@pytest.mark.parametrize("field", ["facility", "route", "eta", "geometry", "needs",
                                  "demand", "snapshot", "patients"])
def test_material_change_requires_new_confirmation(req, field):
    data = req.model_dump()
    if field == "facility":
        data["facility_id"] = data["route"]["facility_id"] = "FAC-OTHER"
    elif field == "route":
        data["route"]["route_id"] = "ROUTE-OTHER"
    elif field == "eta":
        data["route"]["eta_s"] += 10
    elif field == "geometry":
        data["route"]["geometry"][-1]["lat"] += 0.01
    elif field == "needs":
        data["care_needs"] = ["simulation_only"]
    elif field == "demand":
        data["resource_demand"]["general_bed"] = 1
    elif field == "snapshot":
        data["snapshot_version"] += 1
    else:
        data["patient_count"] = 1
    changed = TransportRequest.model_validate(data)
    result = reserve_transport(changed)
    assert (result.state, result.reason_code, result.plan) == ("hold", "CONFLICT", None)
    assert reserve_transport(req).state == "planned"


def test_changed_count_above_capacity(req):
    req.patient_count = 3
    assert reserve_transport(req).reason_code == "INSUFFICIENT_CAPACITY"


def test_need_order_not_material(req):
    req.care_needs = list(reversed(req.care_needs))
    assert reserve_transport(req).state == "planned"


@pytest.mark.parametrize("mode", ["missing", "duplicate"])
def test_missing_or_ambiguous_binding(req, mode):
    def load(name):
        data = load_mock_data(name)
        if name == "h4_reservation_bindings.json":
            return [] if mode == "missing" else data + data
        return data
    assert reserve_transport(req, provider=MockH4Provider(load)).reason_code == "CONFLICT"


def test_future_reservation_completion(req):
    def load(name):
        rows = load_mock_data(name)
        if name == "phase1_expected_trace.json":
            for row in rows:
                if row.get("status") == "completed" and row["payload"].get("task_type") == "emergency.resource.reserve":
                    row["timestamp"] = (req.context.test_clock + timedelta(seconds=10)).isoformat()
        return rows
    assert reserve_transport(req, provider=MockH4Provider(load)).reason_code == "TIMEOUT"


def test_task_response_wrong_scenario(req):
    def load(name):
        rows = load_mock_data(name)
        if name == "phase1_expected_trace.json":
            for row in rows:
                if row.get("status") == "completed" and row["payload"].get("task_type") == "emergency.resource.reserve":
                    row["scenario_id"] = "SCN-WRONG"
        return rows
    assert reserve_transport(req, provider=MockH4Provider(load)).reason_code == "INVALID_INPUT"


def test_future_route_completion(routes):
    candidates, _ = routes
    def load(name):
        rows = load_mock_data(name)
        for row in rows:
            if row.get("status") == "completed":
                row["timestamp"] = (candidates.context.test_clock + timedelta(seconds=10)).isoformat()
        return rows
    result = fetch_routes(candidates, provider=MockH4Provider(load))
    assert not result.routes and result.failures[0].reason_code == "TIMEOUT"


def test_route_provider_unavailable(routes):
    def load(_):
        raise FileNotFoundError()
    result = fetch_routes(routes[0], provider=MockH4Provider(load))
    assert result.failures[0].reason_code == "SERVICE_UNAVAILABLE"


def test_route_policy_can_prefer_longer_validity(routes):
    candidates, evidence = routes
    original = evidence.routes[0]
    short = Route.model_validate({**original.model_dump(), "route_id": "FAST-SHORT",
                                 "eta_s": 240,
                                 "valid_until": candidates.context.test_clock + timedelta(seconds=10)})
    evidence.routes.append(short)
    report = compare_routes(candidates, evidence, 1, candidates.context.test_clock)
    assert report["decisions"][0]["selected_route_id"] == original.route_id
    assert report["weights"] == {"eta": 0.7, "validity": 0.3}


def test_fleet_policy_can_prefer_capacity_fit(req):
    report = optimize_transport(req, fleet(req, option(req, "FAST-LARGE", capacity_patients=8, pickup_eta_s=30),
                                             option(req, "SLIGHTLY-SLOWER-FIT", pickup_eta_s=60)),
                                1, req.context.test_clock)
    assert report["selected_resource_id"] == "SLIGHTLY-SLOWER-FIT"
    assert report["alternatives"][0]["score"] > report["alternatives"][1]["score"]


@pytest.mark.parametrize("changes", [{"available": False}, {"capacity_patients": 1},
                                     {"capacity_patients": 3}, {"available": None}])
def test_replan_when_reserved_vehicle_changes(req, changes):
    plan = reserve_transport(req).plan
    snapshot = fleet(req, option(req, **changes), option(req, "AMB-NEW"))
    result = review_transport_change(plan, snapshot, 1, req.context.test_clock)
    assert result["state"] == "proposed" and not result["old_plan_usable"]
    assert not result["reservation_confirmed"]
    new = TransportRequest.model_validate(result["proposed_request"])
    assert new.plan_version == plan.plan_version + 1
    assert reserve_transport(new).state == "hold"


def test_replan_no_alternative(req):
    plan = reserve_transport(req).plan
    result = review_transport_change(plan, fleet(req, option(req, available=False)), 1, req.context.test_clock)
    assert result["state"] == "hold" and result["proposed_request"] is None


def test_replan_valid_reservation_unchanged(req):
    plan = reserve_transport(req).plan
    assert review_transport_change(plan, fleet(req, option(req)), 1, req.context.test_clock)["state"] == "unchanged"


def test_replan_new_road_and_fleet(req, routes):
    plan = reserve_transport(req).plan
    candidates, evidence = routes
    alternative = Route.model_validate({**req.route.model_dump(), "route_id": "NEW-ROAD",
                                       "road_state_version": 2})
    evidence.routes.append(alternative)
    snapshot = fleet(req, option(req, "AMB-NEW"), version=2)
    result = review_transport_change(plan, snapshot, 2, req.context.test_clock,
                                     candidates=candidates, evidence=evidence)
    assert result["state"] == "proposed" and result["proposed_request"]["route"]["route_id"] == "NEW-ROAD"
    assert result["proposed_resource_id"] == "AMB-NEW"


def test_replan_old_road_without_evidence_holds(req):
    plan = reserve_transport(req).plan
    result = review_transport_change(plan, fleet(req, option(req), version=2), 2, req.context.test_clock)
    assert result["state"] == "hold" and "NO_FRESH_ROUTE" in result["reasons"]


def test_expired_road_event_not_used_for_new_route(req):
    plan = reserve_transport(req).plan
    event = load_mock_data("road_events.json")[0]
    context = Context.model_validate({**plan.context.model_dump(), "incident_id": event["incident_id"],
                                      "scenario_id": event["scenario_id"], "correlation_id": event["correlation_id"]})
    plan = plan.model_copy(update={"context": context})
    result = review_road_change(plan, event, plan.valid_until)
    assert result["reason"] == "EXPIRED_ROAD_EVENT" and not result["old_plan_usable"]
    assert result["route_comparison"] is None
    event = deepcopy(event)
    event["payload"]["effective_until"] = event["payload"]["effective_from"]
    with pytest.raises(ValueError, match="validity window"):
        review_road_change(plan, event, context.test_clock)


def test_replan_api(req):
    app = FastAPI()
    app.include_router(router)
    plan = reserve_transport(req).plan
    snapshot = fleet(req, option(req, available=False), option(req, "AMB-NEW"))
    response = TestClient(app).post("/h4/replan/transport", json={
        "plan": plan.model_dump(mode="json"), "fleet": snapshot.model_dump(mode="json"),
        "road_state_version": 1, "now": req.context.test_clock.isoformat()})
    assert response.status_code == 200 and response.json()["proposed_resource_id"] == "AMB-NEW"


@pytest.mark.parametrize("size", [10, 100, 1000])
def test_scaled_optimization(req, routes, size):
    candidates, _ = routes
    route_set = RouteSet(context=candidates.context, routes=[
        Route.model_validate({**req.route.model_dump(), "route_id": f"R-{i:04}", "eta_s": 300+i})
        for i in range(size)])
    snapshot = fleet(req, *(option(req, f"A-{i:04}", pickup_eta_s=120+i) for i in range(size)))
    start = perf_counter()
    route_report = compare_routes(candidates, route_set, 1, req.context.test_clock)
    fleet_report = optimize_transport(req, snapshot, 1, req.context.test_clock)
    elapsed = perf_counter() - start
    assert route_report["decisions"][0]["selected_route_id"] == "R-0000"
    assert fleet_report["selected_resource_id"] == "A-0000"
    assert len(fleet_report["alternatives"]) == size
    print(f"H4 scale {size} routes + {size} vehicles: {elapsed*1000:.2f} ms")
    # Broad timeout detects pathological slowdowns; not a real-time guarantee.
    assert elapsed < 10


@pytest.mark.parametrize("field", ["observed_at", "valid_until"])
def test_future_or_expired_capacity_evidence(req, field):
    def load(name):
        rows = load_mock_data(name)
        if name == "ambulance_capacity.json":
            offset = 1 if field == "observed_at" else 0
            rows[0][field] = (req.context.test_clock + timedelta(seconds=offset)).isoformat()
            if field == "valid_until":
                rows[0]["observed_at"] = (req.context.test_clock - timedelta(seconds=1)).isoformat()
        return rows
    assert reserve_transport(req, provider=MockH4Provider(load)).reason_code == "STALE_DATA"


def test_custom_validity_weight_visible_through_api():
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).post("/h4/custom", json={
        "patient_count": 2, "road_state_version": 1,
        "routes": [
            {"eta_s": 240, "road_state_version": 1, "available": True, "fresh": True, "valid_for_s": 10},
            {"eta_s": 300, "road_state_version": 1, "available": True, "fresh": True, "valid_for_s": 600},
        ],
        "ambulances": [{"capacity_patients": 2, "pickup_eta_s": 100, "available": True, "fresh": True}],
    })
    assert response.status_code == 200
    assert response.json()["selected_route_id"] == "ROUTE-02"


def test_same_version_route_withdrawn_triggers_replan(req, routes):
    plan = reserve_transport(req).plan
    candidates, _ = routes
    replacement = Route.model_validate({**req.route.model_dump(), "route_id": "REPLACEMENT"})
    evidence = RouteSet(context=req.context, routes=[replacement])
    result = review_transport_change(plan, fleet(req, option(req)), 1, req.context.test_clock,
                                     candidates=candidates, evidence=evidence)
    assert result["state"] == "proposed" and not result["old_plan_usable"]
    assert "CURRENT_ROUTE_NOT_ELIGIBLE" in result["reasons"]
