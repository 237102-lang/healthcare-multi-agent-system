"""Synthetic transport option optimization; never reserves or dispatches."""
from collections import Counter
from datetime import datetime
from typing import Literal

from pydantic import StrictBool

from backend.schemas.internal import Count, Evidence, PlanKey, Positive, Str, TransportRequest


class FleetOption(Evidence):
    resource_id: Str
    available: StrictBool | None
    capacity_patients: Positive | None
    pickup_eta_s: Count | None
    simulated: Literal[True] = True


class FleetSnapshot(PlanKey):
    road_state_version: Count
    options: list[FleetOption]


def optimize_transport(request: TransportRequest, fleet: FleetSnapshot,
                       road_version: int, now: datetime) -> dict:
    """Minimize synthetic total ETA under explicit capacity and freshness constraints."""
    request = TransportRequest.model_validate(request)
    fleet = FleetSnapshot.model_validate(fleet)
    if (request.context, request.plan_id, request.plan_version) != (
        fleet.context, fleet.plan_id, fleet.plan_version
    ):
        raise ValueError("Fleet evidence belongs to another plan")
    if type(road_version) is not int or road_version < 0:
        raise ValueError("Invalid road version")
    if now.utcoffset() is None or now < request.context.test_clock:
        raise ValueError("Invalid simulation clock")

    blocked = []
    if request.route.road_state_version != road_version:
        blocked.append("STALE_ROUTE_VERSION")
    if request.route.valid_until <= now:
        blocked.append("EXPIRED_ROUTE")
    if fleet.road_state_version != road_version:
        blocked.append("STALE_FLEET_ROAD_VERSION")

    ids = Counter(o.resource_id for o in fleet.options)
    accepted, excluded = [], []
    for option in fleet.options:
        reasons = list(blocked)
        if ids[option.resource_id] != 1:
            reasons.append("DUPLICATE_RESOURCE")
        if not option.fresh(now):
            reasons.append("STALE_FLEET_EVIDENCE")
        if option.available is not True:
            reasons.append("UNAVAILABLE_OR_UNKNOWN")
        if option.capacity_patients is None:
            reasons.append("UNKNOWN_CAPACITY")
        elif option.capacity_patients < request.patient_count:
            reasons.append("INSUFFICIENT_CAPACITY")
        if option.pickup_eta_s is None:
            reasons.append("UNKNOWN_PICKUP_ETA")
        row = option.model_dump(mode="json")
        if reasons:
            excluded.append({**row, "reasons": reasons})
            continue
        accepted.append({**row,
                         "total_eta_s": option.pickup_eta_s + request.route.eta_s,
                         "spare_capacity": option.capacity_patients - request.patient_count})

    # Prefer faster options; preserve larger vehicles when ETAs tie.
    accepted.sort(key=lambda o: (o["total_eta_s"], o["spare_capacity"], o["resource_id"]))
    best = accepted[0] if accepted else None
    return {
        "simulated": True, "reservation_confirmed": False,
        "context": request.context.model_dump(mode="json"),
        "plan_id": request.plan_id, "plan_version": request.plan_version,
        "facility_id": request.facility_id, "route_id": request.route.route_id,
        "road_state_version": road_version, "now": now.isoformat(),
        "patient_count": request.patient_count,
        "state": "proposed" if best else "hold",
        "selected_resource_id": best["resource_id"] if best else None,
        "reason": "Lowest valid total ETA" if best else "No eligible transport option",
        "blocked": blocked, "alternatives": accepted, "excluded": excluded,
    }
