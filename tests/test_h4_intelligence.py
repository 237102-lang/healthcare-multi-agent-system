from datetime import timedelta
from pathlib import Path

import pytest

from backend.agents.h4_intelligence import compare_routes
from backend.schemas.internal import CandidateSet, Point, Route, RouteFailure, RouteSet

EXAMPLES = Path(__file__).resolve().parents[1] / "contracts" / "examples"


@pytest.fixture
def evidence():
    candidates = CandidateSet.model_validate_json((EXAMPLES / "h3_candidates.json").read_text())
    routes = RouteSet.model_validate_json((EXAMPLES / "h4_route_output.json").read_text())
    return candidates, routes


def run(evidence, version=1, now=None):
    candidates, routes = evidence
    return compare_routes(candidates, routes, version, now or candidates.context.test_clock)


def add_route(routes, **changes):
    data = routes.routes[0].model_dump()
    data.update(changes)
    routes.routes.append(Route.model_validate(data))


def test_fastest_valid_route(evidence):
    _, routes = evidence
    add_route(routes, route_id="SYN-FAST", eta_s=240)
    result = run(evidence)
    decision = result["decisions"][0]
    assert decision["selected_route_id"] == "SYN-FAST"
    assert [r["eta_s"] for r in decision["alternatives"]] == [240, 300]


def test_stale_fast_route_is_excluded(evidence):
    _, routes = evidence
    add_route(routes, route_id="SYN-STALE", eta_s=100, road_state_version=0)
    result = run(evidence)
    assert result["decisions"][0]["selected_route_id"] == "ROUTE-LOCAL-01"
    assert result["excluded"][0]["reasons"] == ["STALE_ROAD_VERSION"]


def test_road_version_change_requires_fresh_evidence(evidence):
    assert run(evidence, version=2)["state"] == "hold"
    _, routes = evidence
    add_route(routes, route_id="SYN-FRESH", eta_s=420, road_state_version=2)
    assert run(evidence, version=2)["decisions"][0]["selected_route_id"] == "SYN-FRESH"


def test_expiry_boundary(evidence):
    _, routes = evidence
    assert run(evidence, now=routes.routes[0].valid_until)["state"] == "hold"


def test_endpoint_mismatch(evidence):
    _, routes = evidence
    routes.routes[0].geometry[-1] = Point(lat=0.0, lon=0.0)
    assert run(evidence)["excluded"][0]["reasons"] == ["ENDPOINT_MISMATCH"]


def test_duplicate_route_ids(evidence):
    _, routes = evidence
    add_route(routes)
    result = run(evidence)
    assert result["state"] == "hold"
    assert all("DUPLICATE_ROUTE_ID" in r["reasons"] for r in result["excluded"])


def test_provider_failure_blocks_facility(evidence):
    _, routes = evidence
    routes.failures.append(RouteFailure(facility_id=routes.routes[0].facility_id, reason_code="NO_ROUTE"))
    assert run(evidence)["state"] == "hold"


def test_equal_eta_tie_is_deterministic(evidence):
    _, routes = evidence
    add_route(routes, route_id="A-SYN", eta_s=300)
    assert run(evidence)["decisions"][0]["selected_route_id"] == "A-SYN"


def test_empty_route_set(evidence):
    _, routes = evidence
    routes.routes.clear()
    assert run(evidence)["state"] == "hold"


def test_mismatched_context(evidence):
    _, routes = evidence
    routes.context.scenario_id = "OTHER-SCENARIO"
    with pytest.raises(ValueError, match="contexts"):
        run(evidence)


def test_clock_cannot_move_backwards(evidence):
    candidates, _ = evidence
    with pytest.raises(ValueError, match="clock"):
        run(evidence, now=candidates.context.test_clock - timedelta(seconds=1))
