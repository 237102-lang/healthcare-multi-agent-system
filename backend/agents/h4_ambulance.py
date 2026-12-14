
import json
from pathlib import Path

from backend.schemas.internal import (
    CandidateSet,
    Route,
    RouteSet,
    RouteFailure,
    TransportRequest,
    TransportResult,
    TransportPlan,
    Reservation,
    Point,
    Reason,
)

from backend.hub_adapter import (
    validate_message,
    ReplayLedger,
)

ROOT = Path(__file__).resolve().parents[2]
MOCK_DIR = ROOT / "mock_integrations"


def load_mock_data(filename):
    path = MOCK_DIR / filename

    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def fetch_routes(data: CandidateSet) -> RouteSet:
    data = CandidateSet.model_validate(data)

    messages = load_mock_data("transportation_routes.json")
    routes = []
    failures = []

    for candidate in data.candidates:
        requests = [
            m for m in messages
            if m["message_type"] == "task_request"
            and m["payload"]["task_type"] == "transportation.route.plan"
            and m["incident_id"] == data.context.incident_id
            and m["correlation_id"] == str(data.context.correlation_id)
            and m["scenario_id"] == data.context.scenario_id
            and m["payload"]["origin"] == data.origin.model_dump()
            and m["payload"]["destination"] == candidate.location.model_dump()
        ]

        if not requests:
            failures.append(RouteFailure(
                facility_id=candidate.facility_id,
                reason_code="NO_ROUTE"
            ))
            continue

        request = requests[-1]

        task_messages = [
            m for m in messages
            if m.get("task_id") == request["task_id"]
        ]

        try:
            ledger = ReplayLedger()

            for message in task_messages:
                ledger.accept(message)

            results = [
                m for m in task_messages
                if m["message_type"] == "task_status"
                and m["status"] in ("completed", "failed", "cancelled")
            ]

            if not results:
                reason = "TIMEOUT"

            elif results[-1]["status"] != "completed":
                reason = results[-1]["payload"]["reason_code"]

            else:
                result = results[-1]
                payload = result["payload"]

                route = Route(
                    facility_id=candidate.facility_id,
                    route_id=payload["route_id"],
                    geometry=[
                        Point(lat=lat, lon=lon)
                        for lon, lat in payload["geometry"]["coordinates"]
                    ],
                    eta_s=payload["eta_s"],
                    road_state_version=payload["road_state_version"],
                    valid_until=payload["valid_until"],
                    source_ref=result["message_id"]
                )

                if route.valid_until <= data.context.test_clock:
                    reason = "STALE_DATA"
                else:
                    routes.append(route)
                    continue

        except (ValueError, KeyError, TypeError):
            reason = "INVALID_INPUT"

        failures.append(RouteFailure(
            facility_id=candidate.facility_id,
            reason_code=reason
        ))

    return RouteSet(
        context=data.context,
        routes=routes,
        failures=failures
    )



def reserve_transport(data: TransportRequest) -> TransportResult:
    data = TransportRequest.model_validate(data)

    def hold(reason):
        return TransportResult(
            context=data.context,
            plan_id=data.plan_id,
            plan_version=data.plan_version,
            state="hold",
            reason_code=reason
        )

    messages = load_mock_data("phase1_expected_trace.json")

    requests = [
        m for m in messages
        if m["message_type"] == "task_request"
        and m["payload"]["task_type"] == "emergency.resource.reserve"
        and m["incident_id"] == data.context.incident_id
        and m["correlation_id"] == str(data.context.correlation_id)
        and m["scenario_id"] == data.context.scenario_id
        and m["payload"]["plan_id"] == data.plan_id
        and m["payload"]["plan_version"] == data.plan_version
    ]

    if not requests:
        return hold("SERVICE_UNAVAILABLE")

    request = requests[-1]

    try:
        ledger = ReplayLedger()

        task_messages = [
            m for m in messages
            if m.get("task_id") == request["task_id"]
        ]

        for message in task_messages:
            ledger.accept(message)

        results = [
            m for m in task_messages
            if m.get("status") in (
                "completed", "failed", "cancelled", "rejected"
            )
        ]

        if not results:
            return hold("TIMEOUT")

        result = results[-1]
        payload = result["payload"]

        if result["status"] != "completed":
            return hold(payload["reason_code"])


        capacity_records = load_mock_data("ambulance_capacity.json")
        
        matches = [
            item for item in capacity_records
            if item["resource_id"] == payload["resource_id"]
            and item["reservation_id"] == payload["reservation_id"]
            and item["incident_id"] == data.context.incident_id
            and item["scenario_id"] == data.context.scenario_id
            and item["simulated"] is True
        ]

        if len(matches) != 1:
            return hold("INSUFFICIENT_CAPACITY")

        capacity = matches[0]
        

        reservation = Reservation(
            reservation_id=payload["reservation_id"],
            resource_id=payload["resource_id"],
            expires_at=payload["expires_at"],
            source_ref=result["message_id"],
            capacity_patients=capacity["capacity_patients"],
            capacity_source_ref=capacity["capacity_source_ref"]
        )

        if data.patient_count > reservation.capacity_patients:
            return hold("INSUFFICIENT_CAPACITY")

        valid_until = min(
            data.route.valid_until,
            reservation.expires_at
        )

        if valid_until <= data.context.test_clock:
            return hold("STALE_DATA")

        plan = TransportPlan(
            **data.model_dump(),
            reservation=reservation,
            valid_until=valid_until
        )

        return TransportResult(
            context=data.context,
            plan_id=data.plan_id,
            plan_version=data.plan_version,
            state="planned",
            plan=plan
        )

    except (ValueError, KeyError, TypeError):
        return hold("INVALID_INPUT")


def validate_road_state(
    route: Route,
    current_road_state_version: int
) -> bool:
    return route.road_state_version == current_road_state_version  


def get_road_events(context):
    messages = load_mock_data("road_events.json")

    events = []

    for message in messages:
        if (
            message["incident_id"] == context.incident_id
            and message["correlation_id"] == str(context.correlation_id)
            and message["scenario_id"] == context.scenario_id
        ):
            validate_message(message)
            events.append(message)

    return events


def requires_reassessment(plan: TransportPlan, event: dict) -> bool:
    validate_message(event)

    if event.get("event_type") not in (
        "transportation.road.closed",
        "transportation.road.reopened"
    ):
        return False

    if (
        event["incident_id"] != plan.context.incident_id
        or event["correlation_id"] != str(plan.context.correlation_id)
        or event["scenario_id"] != plan.context.scenario_id
    ):
        return False

    new_version = event["payload"]["road_state_version"]

    return new_version > plan.route.road_state_version

