import json
from pathlib import Path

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


def fetch_routes(data: CandidateSet) -> RouteSet:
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

    return RouteSet(context=data.context, routes=routes, failures=failures)


def _capacity(data, payload):
    matches = [item for item in load_mock_data("ambulance_capacity.json")
               if item["resource_id"] == payload["resource_id"]
               and item["reservation_id"] == payload["reservation_id"]
               and item["incident_id"] == data.context.incident_id
               and item["scenario_id"] == data.context.scenario_id
               and item["simulated"] is True]
    return matches[0] if len(matches) == 1 else None


def reserve_transport(data: TransportRequest) -> TransportResult:
    data = TransportRequest.model_validate(data)
    key = dict(context=data.context, plan_id=data.plan_id, plan_version=data.plan_version)

    def hold(reason):
        return TransportResult(**key, state="hold", reason_code=reason)

    messages = load_mock_data("phase1_expected_trace.json")
    requests = _requests(messages, data.context, "emergency.resource.reserve",
                         plan_id=data.plan_id, plan_version=data.plan_version)
    if not requests:
        return hold("SERVICE_UNAVAILABLE")

    try:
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
        if valid_until <= data.context.test_clock:
            return hold("STALE_DATA")

        plan = TransportPlan(**data.model_dump(), reservation=reservation, valid_until=valid_until)
        return TransportResult(**key, state="planned", plan=plan)
    except (ValueError, KeyError, TypeError):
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
