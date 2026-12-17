from datetime import timedelta
from pathlib import Path

import pytest

from backend.agents.h4_transport import FleetOption, FleetSnapshot, optimize_transport
from backend.schemas.internal import TransportRequest


@pytest.fixture
def request_data():
    path = Path(__file__).resolve().parents[1] / "contracts/examples/h4_transport_input.json"
    return TransportRequest.model_validate_json(path.read_text())


def option(req, resource_id="SYN-A", **changes):
    fields = dict(resource_id=resource_id, available=True, capacity_patients=2,
                  pickup_eta_s=120, source_ref="SYN-FLEET-EVIDENCE",
                  observed_at=req.context.test_clock,
                  valid_until=req.route.valid_until)
    fields.update(changes)
    return FleetOption(**fields)


def run(req, options, version=None, now=None, fleet_version=None, **changes):
    version = req.route.road_state_version if version is None else version
    fields = dict(context=req.context, plan_id=req.plan_id, plan_version=req.plan_version,
                  road_state_version=version if fleet_version is None else fleet_version,
                  options=options)
    fields.update(changes)
    return optimize_transport(req, FleetSnapshot(**fields), version,
                              now or req.context.test_clock)


def test_fastest_valid_option(request_data):
    r = request_data
    result = run(r, [option(r, "SYN-SLOW", pickup_eta_s=240), option(r),
                     option(r, "SYN-SMALL", capacity_patients=1, pickup_eta_s=1)])
    assert result["selected_resource_id"] == "SYN-A"
    assert result["alternatives"][0]["total_eta_s"] == 120 + r.route.eta_s
    assert result["excluded"][0]["reasons"] == ["INSUFFICIENT_CAPACITY"]
    assert result["state"] == "proposed" and not result["reservation_confirmed"]


@pytest.mark.parametrize("field,value,reason", [
    ("available", False, "UNAVAILABLE_OR_UNKNOWN"),
    ("available", None, "UNAVAILABLE_OR_UNKNOWN"),
    ("capacity_patients", None, "UNKNOWN_CAPACITY"),
    ("pickup_eta_s", None, "UNKNOWN_PICKUP_ETA"),
])
def test_missing_or_unavailable_evidence(request_data, field, value, reason):
    result = run(request_data, [option(request_data, **{field: value})])
    assert result["state"] == "hold"
    assert reason in result["excluded"][0]["reasons"]


def test_stale_road(request_data):
    r = request_data
    result = run(r, [option(r)], version=r.route.road_state_version + 1)
    assert "STALE_ROUTE_VERSION" in result["blocked"]
    assert result["state"] == "hold"


def test_stale_fleet_version(request_data):
    r = request_data
    assert run(r, [option(r)], fleet_version=r.route.road_state_version + 1)["state"] == "hold"


def test_expired_fleet(request_data):
    r = request_data
    result = run(r, [option(r, valid_until=r.context.test_clock + timedelta(seconds=1))],
                 now=r.context.test_clock + timedelta(seconds=2))
    assert result["excluded"][0]["reasons"] == ["STALE_FLEET_EVIDENCE"]


def test_expired_route(request_data):
    r = request_data
    result = run(r, [option(r)], now=r.route.valid_until)
    assert "EXPIRED_ROUTE" in result["blocked"]


def test_duplicate_resources(request_data):
    r = request_data
    assert run(r, [option(r), option(r)])['state'] == 'hold'


def test_tie_break(request_data):
    r = request_data
    result = run(r, [option(r, "SYN-B"), option(r, "SYN-C", capacity_patients=4), option(r)])
    assert result["selected_resource_id"] == "SYN-A"


def test_plan_mismatch(request_data):
    with pytest.raises(ValueError, match="another plan"):
        run(request_data, [], plan_version=request_data.plan_version + 1)


def test_empty_fleet(request_data):
    assert run(request_data, [])['state'] == 'hold'
