import json
from datetime import datetime
from pathlib import Path

from backend.agents.h4_intelligence import compare_routes
from backend.agents.h4_transport import FleetSnapshot, optimize_transport
from backend.hub_adapter import ReplayLedger, validate_message
from backend.schemas.internal import (
    CandidateSet, Point, Reservation, Route, RouteFailure, RouteSet,
    TransportPlan, TransportRequest, TransportResult,
)

ROOT = Path(__file__).resolve().parents[2]
MOCK_DIR = ROOT / "mock_integrations"


def load_mock_data(filename):
    return json.loads((MOCK_DIR / filename).read_text(encoding="utf-8"))


def _same_context(message, context):
    return (
        message["incident_id"] == context.incident_id
        and message["correlation_id"] == str(context.correlation_id)
        and message["scenario_id"] == context.scenario_id
    )


def _requests(messages, context, task_type, **fields):
    return [m for m in messages
            if m["message_type"] == "task_request"
            and m["payload"]["task_type"] == task_type
            and _same_context(m, context)
            and all(m["payload"][k] == v for k, v in fields.items())]


def _task_result(messages, request, statuses, status_only=False):
    ledger = ReplayLedger()
    results = []
    for m in messages:
        if m.get("task_id") != request["task_id"]:
            continue
        ledger.accept(m)
        if m.get("status") in statuses and (
            not status_only or m["message_type"] == "task_status"
        ):
            results.append(m)
    return results[-1] if results else None


def _read_route(result, facility_id):
    p = result["payload"]
    return Route(
        facility_id=facility_id, route_id=p["route_id"],
        geometry=[Point(lat=lat, lon=lon) for lon, lat in p["geometry"]["coordinates"]],
        eta_s=p["eta_s"], road_state_version=p["road_state_version"],
        valid_until=p["valid_until"], source_ref=result["message_id"],
    )


def select_routes(data: CandidateSet, evidence: RouteSet,
                  current_road_state_version: int) -> RouteSet:
    """Convert validated synthetic alternatives into the H3 route contract."""
    data = CandidateSet.model_validate(data)
    evidence = RouteSet.model_validate(evidence)
    report = compare_routes(data, evidence, current_road_state_version,
                            data.context.test_clock)
    routes, failures = [], []
    provider = {f.facility_id: f.reason_code for f in evidence.failures}
    for decision in report["decisions"]:
        facility = decision["facility_id"]
        if decision["selected_route_id"] is not None:
            routes.append(Route.model_validate(decision["alternatives"][0]))
            continue
        rejected = [r["reasons"] for r in report["excluded"]
                    if r["facility_id"] == facility]
        if facility in provider:
            reason = provider[facility]
        elif any("ENDPOINT_MISMATCH" in r or "DUPLICATE_ROUTE_ID" in r
                 for r in rejected):
            reason = "INVALID_INPUT"
        elif rejected:
            reason = "STALE_DATA"
        else:
            reason = "NO_ROUTE"
        failures.append(RouteFailure(facility_id=facility, reason_code=reason))
    return RouteSet(context=data.context, routes=routes, failures=failures)


def fetch_routes(data: CandidateSet, *,
                 current_road_state_version: int | None = None) -> RouteSet:
    """Replay provider evidence; apply current-version policy when supplied."""
    data = CandidateSet.model_validate(data)
    messages = load_mock_data("transportation_routes.json")
    routes, failures = [], []

    for candidate in data.candidates:
        requests = _requests(
            messages, data.context, "transportation.route.plan",
            origin=data.origin.model_dump(), destination=candidate.location.model_dump(),
        )
        reason = "NO_ROUTE"
        if requests:
            try:
                result = _task_result(messages, requests[-1],
                                      ("completed", "failed", "cancelled"), status_only=True)
                if result is None:
                    reason = "TIMEOUT"
                elif result["status"] != "completed":
                    reason = result["payload"]["reason_code"]
                else:
                    route = _read_route(result, candidate.facility_id)
                    if route.valid_until > data.context.test_clock:
                        routes.append(route)
                        continue
                    reason = "STALE_DATA"
            except (ValueError, KeyError, TypeError):
                reason = "INVALID_INPUT"

        failures.append(RouteFailure(facility_id=candidate.facility_id, reason_code=reason))

    evidence = RouteSet(context=data.context, routes=routes, failures=failures)
    if current_road_state_version is not None:
        return select_routes(data, evidence, current_road_state_version)
    # The original graph passes only CandidateSet; H3 validates the road version.
    return evidence


def _capacity(data, payload):
    matches = [item for item in load_mock_data("ambulance_capacity.json")
               if item["resource_id"] == payload["resource_id"]
               and item["reservation_id"] == payload["reservation_id"]
               and item["incident_id"] == data.context.incident_id
               and item["scenario_id"] == data.context.scenario_id
               and item["simulated"] is True]
    return matches[0] if len(matches) == 1 else None


def reserve_transport(data: TransportRequest, *, fleet: FleetSnapshot | None = None,
                      current_road_state_version: int | None = None,
                      now: datetime | None = None) -> TransportResult:
    """Replay C4 confirmation; optionally check coordinator-supplied fleet evidence."""
    data = TransportRequest.model_validate(data)
    key = dict(context=data.context, plan_id=data.plan_id, plan_version=data.plan_version)

    def hold(reason):
        return TransportResult(**key, state="hold", reason_code=reason)

    now = data.context.test_clock if now is None else now
    eligible = None
    try:
        if now.utcoffset() is None or now < data.context.test_clock:
            return hold("INVALID_INPUT")
        if current_road_state_version is not None:
            if type(current_road_state_version) is not int or current_road_state_version < 0:
                return hold("INVALID_INPUT")
            if not validate_road_state(data.route, current_road_state_version):
                return hold("STALE_DATA")
        if data.route.valid_until <= now:
            return hold("STALE_DATA")

        if fleet is not None:
            if current_road_state_version is None:
                return hold("INVALID_INPUT")
            report = optimize_transport(data, fleet, current_road_state_version, now)
            if report["blocked"]:
                return hold("STALE_DATA")
            eligible = {o["resource_id"]: o for o in report["alternatives"]}
            if not eligible:
                reasons = {r for o in report["excluded"] for r in o["reasons"]}
                if "STALE_FLEET_EVIDENCE" in reasons:
                    return hold("STALE_DATA")
                if reasons & {"UNKNOWN_CAPACITY", "INSUFFICIENT_CAPACITY"}:
                    return hold("INSUFFICIENT_CAPACITY")
                return hold("SERVICE_UNAVAILABLE")

        messages = load_mock_data("phase1_expected_trace.json")
        requests = _requests(messages, data.context, "emergency.resource.reserve",
                             plan_id=data.plan_id, plan_version=data.plan_version,
                             resource_type="ambulance")
        if not requests:
            return hold("SERVICE_UNAVAILABLE")

        result = _task_result(messages, requests[-1], ("completed", "failed", "cancelled", "rejected"))
        if result is None:
            return hold("TIMEOUT")
        p = result["payload"]
        if result["status"] != "completed":
            return hold(p["reason_code"])

        capacity = _capacity(data, p)
        if capacity is None:
            return hold("INSUFFICIENT_CAPACITY")

        reservation = Reservation(
            reservation_id=p["reservation_id"], resource_id=p["resource_id"],
            expires_at=p["expires_at"], source_ref=result["message_id"],
            capacity_patients=capacity["capacity_patients"],
            capacity_source_ref=capacity["capacity_source_ref"],
        )
        if data.patient_count > reservation.capacity_patients:
            return hold("INSUFFICIENT_CAPACITY")

        valid_until = min(data.route.valid_until, reservation.expires_at)
        if eligible is not None:
            # C4 owns the resource assignment; the preferred option is advisory.
            confirmed = eligible.get(reservation.resource_id)
            if confirmed is None:
                return hold("CONFLICT")
            if confirmed["capacity_patients"] != reservation.capacity_patients:
                return hold("CONFLICT")
            valid_until = min(valid_until, datetime.fromisoformat(confirmed["valid_until"]))
        if valid_until <= now:
            return hold("STALE_DATA")

        plan = TransportPlan(**data.model_dump(), reservation=reservation, valid_until=valid_until)
        return TransportResult(**key, state="planned", plan=plan)
    except OSError:
        return hold("SERVICE_UNAVAILABLE")
    except (ValueError, KeyError, TypeError, AttributeError):
        return hold("INVALID_INPUT")


def validate_road_state(route: Route, current_road_state_version: int) -> bool:
    return route.road_state_version == current_road_state_version


def get_road_events(context):
    events = []
    for message in load_mock_data("road_events.json"):
        if _same_context(message, context):
            validate_message(message)
            events.append(message)
    return events


def requires_reassessment(plan: TransportPlan, event: dict) -> bool:
    validate_message(event)
    if event.get("event_type") not in ("transportation.road.closed", "transportation.road.reopened"):
        return False
    if not _same_context(event, plan.context):
        return False
    return event["payload"]["road_state_version"] > plan.route.road_state_version


def h4_bindings(build_transport_request, *, current_road_state_version: int,
                read_fleet=None):
    """H4 callbacks for one synthetic workflow run; rebuild after road changes."""
    from backend.workflows.graph import Binding

    if type(current_road_state_version) is not int or current_road_state_version < 0:
        raise ValueError("Invalid road version")

    def routes(data):
        return fetch_routes(data, current_road_state_version=current_road_state_version)

    def reserve(data):
        fleet = read_fleet(data) if read_fleet is not None else None
        if read_fleet is not None and fleet is None:
            return TransportResult(context=data.context, plan_id=data.plan_id,
                                   plan_version=data.plan_version, state="hold",
                                   reason_code="SERVICE_UNAVAILABLE")
        return reserve_transport(data, fleet=fleet,
                                 current_road_state_version=current_road_state_version)

    return {"fetch_routes": Binding(lambda state: state["candidates"], routes),
            "reserve_transport": Binding(build_transport_request, reserve)}
