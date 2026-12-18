from datetime import datetime

from backend.agents.h4_intelligence import compare_routes
from backend.agents.h4_provider import H4Provider, MockH4Provider, load_mock_data
from backend.agents.h4_transport import FleetSnapshot, optimize_transport
from backend.hub_adapter import ReplayLedger, validate_message
from backend.schemas.internal import (
    CandidateSet, Point, Reservation, Route, RouteFailure, RouteSet,
    TransportPlan, TransportRequest, TransportResult,
)

def _provider(provider):
    return provider if provider is not None else MockH4Provider(load_mock_data)


def _time(message):
    value = datetime.fromisoformat(message["timestamp"])
    if value.utcoffset() is None:
        raise ValueError("Timestamp needs timezone")
    return value


def _same_context(message, context):
    return (
        message.get("incident_id") == context.incident_id
        and message["correlation_id"] == str(context.correlation_id)
        and message["scenario_id"] == context.scenario_id
    )


def _requests(messages, context, task_type, *, now, **fields):
    return sorted([m for m in messages
            if m["message_type"] == "task_request"
            and m["payload"]["task_type"] == task_type
            and _same_context(m, context)
            and all(m["payload"].get(k) == v for k, v in fields.items())
            and _time(m) <= now], key=_time)


def _task_result(messages, request, statuses, now, status_only=False):
    ledger = ReplayLedger()
    results = []
    previous = None
    for m in messages:
        if m.get("task_id") != request["task_id"]:
            continue
        if m.get("scenario_id") != request["scenario_id"]:
            raise ValueError("Task scenario mismatch")
        timestamp = _time(m)
        if timestamp > now:
            continue
        if previous is not None and timestamp < previous:
            raise ValueError("Task timestamps out of order")
        previous = timestamp
        if ledger.accept(m) == "duplicate":
            continue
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
                 current_road_state_version: int | None = None,
                 provider: H4Provider | None = None) -> RouteSet:
    """Replay provider evidence; apply current-version policy when supplied."""
    data = CandidateSet.model_validate(CandidateSet.model_validate(data).model_dump())
    try:
        messages = _provider(provider).route_messages()
    except OSError:
        return RouteSet(context=data.context, routes=[], failures=[
            RouteFailure(facility_id=c.facility_id, reason_code="SERVICE_UNAVAILABLE")
            for c in data.candidates])
    routes, failures = [], []

    for candidate in data.candidates:
        reason = "NO_ROUTE"
        try:
            requests = _requests(
                messages, data.context, "transportation.route.plan", now=data.context.test_clock,
                origin=data.origin.model_dump(), destination=candidate.location.model_dump(),
            )
            if requests:
                result = _task_result(messages, requests[-1],
                                      ("completed", "failed", "cancelled", "rejected"), data.context.test_clock)
                if result is None:
                    reason = "TIMEOUT"
                elif result["status"] != "completed":
                    reason = result["payload"]["reason_code"]
                else:
                    route = _read_route(result, candidate.facility_id)
                    if (route.geometry[0] != data.origin or route.geometry[-1] != candidate.location):
                        raise ValueError("Route endpoint mismatch")
                    if route.valid_until > data.context.test_clock:
                        routes.append(route)
                        continue
                    reason = "STALE_DATA"
        except (ValueError, KeyError, TypeError, AttributeError):
            reason = "INVALID_INPUT"

        failures.append(RouteFailure(facility_id=candidate.facility_id, reason_code=reason))

    evidence = RouteSet(context=data.context, routes=routes, failures=failures)
    if current_road_state_version is not None:
        return select_routes(data, evidence, current_road_state_version)
    # The original graph passes only CandidateSet; H3 validates the road version.
    return evidence


def _capacity(data, result, provider):
    payload = result["payload"]
    matches = [item for item in provider.capacities()
               if item["resource_id"] == payload["resource_id"]
               and item["reservation_id"] == payload["reservation_id"]
               and item["incident_id"] == data.context.incident_id
               and item["scenario_id"] == data.context.scenario_id
               and item["correlation_id"] == str(data.context.correlation_id)
               and item["confirmation_message_id"] == result["message_id"]
               and item["simulated"] is True]
    return matches[0] if len(matches) == 1 else None


def _matches_reservation(data, request, result, provider):
    """Require the original full plan evidence, not just a plan ID/version."""
    rows = [row for row in provider.reservation_bindings()
            if row["reservation_id"] == result["payload"]["reservation_id"]]
    if len(rows) != 1:
        return False
    matches = [row for row in rows
               if row["task_id"] == request["task_id"]
               and row["request_message_id"] == request["message_id"]
               and row["confirmation_message_id"] == result["message_id"]
               and row["reservation_id"] == result["payload"]["reservation_id"]
               and row["simulated"] is True]
    if len(matches) != 1:
        return False
    original = TransportRequest.model_validate(matches[0]["request"])
    # Set order is not a material change to medical needs.
    left, right = data.model_dump(), original.model_dump()
    left["care_needs"] = sorted(left["care_needs"])
    right["care_needs"] = sorted(right["care_needs"])
    return left == right


def reserve_transport(data: TransportRequest, *, fleet: FleetSnapshot | None = None,
                      current_road_state_version: int | None = None,
                      now: datetime | None = None,
                      provider: H4Provider | None = None) -> TransportResult:
    """Replay C4 confirmation; optionally check coordinator-supplied fleet evidence."""
    data = TransportRequest.model_validate(data)
    key = dict(context=data.context, plan_id=data.plan_id, plan_version=data.plan_version)

    def hold(reason):
        return TransportResult(**key, state="hold", reason_code=reason)

    now = data.context.test_clock if now is None else now
    eligible = None
    try:
        data = TransportRequest.model_validate(data.model_dump())
        provider = _provider(provider)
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

        messages = provider.reservation_messages()
        requests = _requests(messages, data.context, "emergency.resource.reserve", now=now,
                             plan_id=data.plan_id, plan_version=data.plan_version,
                             resource_type="ambulance")
        if not requests:
            return hold("SERVICE_UNAVAILABLE")

        result = _task_result(messages, requests[-1], ("completed", "failed", "cancelled", "rejected"), now)
        if result is None:
            return hold("TIMEOUT")
        p = result["payload"]
        if result["status"] != "completed":
            return hold(p["reason_code"])

        capacity = _capacity(data, result, provider)
        if capacity is None:
            return hold("INSUFFICIENT_CAPACITY")

        observed = datetime.fromisoformat(capacity["observed_at"])
        capacity_until = datetime.fromisoformat(capacity["valid_until"])
        if observed.utcoffset() is None or capacity_until.utcoffset() is None or capacity_until <= observed:
            return hold("INVALID_INPUT")
        if not observed <= now < capacity_until:
            return hold("STALE_DATA")

        reservation = Reservation(
            reservation_id=p["reservation_id"], resource_id=p["resource_id"],
            expires_at=p["expires_at"], source_ref=result["message_id"],
            capacity_patients=capacity["capacity_patients"],
            capacity_source_ref=capacity["capacity_source_ref"],
        )
        if data.patient_count > reservation.capacity_patients:
            return hold("INSUFFICIENT_CAPACITY")

        if not _matches_reservation(data, requests[-1], result, provider):
            return hold("CONFLICT")
        requested_until = datetime.fromisoformat(requests[-1]["payload"]["requested_until"])
        if reservation.expires_at > requested_until:
            return hold("INVALID_INPUT")
        if reservation.expires_at <= _time(result):
            return hold("STALE_DATA")

        valid_until = min(data.route.valid_until, reservation.expires_at, capacity_until)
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


def get_road_events(context, *, provider: H4Provider | None = None):
    events = []
    for message in _provider(provider).road_events():
        if _same_context(message, context):
            validate_message(message)
            events.append(message)
    return events


def requires_reassessment(plan: TransportPlan, event: dict, now=None) -> bool:
    from backend.agents.h4_replanning import review_road_change
    return review_road_change(plan, event, now or plan.context.test_clock)["state"] == "needs_reassessment"


def h4_bindings(build_transport_request, *, current_road_state_version: int,
                read_fleet=None, provider: H4Provider | None = None):
    """H4 callbacks for one synthetic workflow run; rebuild after road changes."""
    from backend.workflows.graph import Binding

    if type(current_road_state_version) is not int or current_road_state_version < 0:
        raise ValueError("Invalid road version")

    def routes(data):
        return fetch_routes(data, current_road_state_version=current_road_state_version, provider=provider)

    def reserve(data):
        fleet = read_fleet(data) if read_fleet is not None else None
        if read_fleet is not None and fleet is None:
            return TransportResult(context=data.context, plan_id=data.plan_id,
                                   plan_version=data.plan_version, state="hold",
                                   reason_code="SERVICE_UNAVAILABLE")
        return reserve_transport(data, fleet=fleet,
                                 current_road_state_version=current_road_state_version, provider=provider)

    return {"fetch_routes": Binding(lambda state: state["candidates"], routes),
            "reserve_transport": Binding(build_transport_request, reserve)}
