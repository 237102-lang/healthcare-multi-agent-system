from pathlib import Path

import pytest

from backend.agents.h4_ambulance import fetch_routes, select_routes
from backend.schemas.internal import CandidateSet, Point, Route, RouteSet

EXAMPLES = Path(__file__).resolve().parents[1] / "contracts" / "examples"


@pytest.fixture
def sample():
    candidates = CandidateSet.model_validate_json((EXAMPLES / "h3_candidates.json").read_text())
    evidence = RouteSet.model_validate_json((EXAMPLES / "h4_route_output.json").read_text())
    return candidates, evidence


def test_fetch_current_version(sample):
    candidates, evidence = sample
    assert fetch_routes(candidates, current_road_state_version=1) == evidence


def test_fetch_changed_version_holds(sample):
    candidates, _ = sample
    result = fetch_routes(candidates, current_road_state_version=2)
    assert not result.routes
    assert result.failures[0].reason_code == "STALE_DATA"


def test_select_fastest_alternative(sample):
    candidates, evidence = sample
    option = evidence.routes[0].model_dump()
    option.update(route_id="SYN-FAST", eta_s=240)
    evidence.routes.append(Route.model_validate(option))
    result = select_routes(candidates, evidence, 1)
    assert len(result.routes) == 1
    assert result.routes[0].route_id == "SYN-FAST"
    assert not result.failures


def test_select_invalid_geometry(sample):
    candidates, evidence = sample
    evidence.routes[0].geometry[-1] = Point(lat=0.0, lon=0.0)
    result = select_routes(candidates, evidence, 1)
    assert not result.routes
    assert result.failures[0].reason_code == "INVALID_INPUT"


def test_legacy_fetch_unchanged(sample):
    candidates, evidence = sample
    assert fetch_routes(candidates) == evidence
