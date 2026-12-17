"""Goal-based route comparison for synthetic H4 research. No external actions."""
from collections import Counter
from datetime import datetime

from backend.schemas.internal import CandidateSet, RouteSet


def compare_routes(candidates: CandidateSet, routes: RouteSet,
                   current_road_state_version: int, now: datetime) -> dict:
    """Rank valid route alternatives per facility, not hospitals against each other."""
    candidates = CandidateSet.model_validate(candidates)
    routes = RouteSet.model_validate(routes)
    if candidates.context != routes.context:
        raise ValueError("Route and candidate contexts must match")
    if type(current_road_state_version) is not int or current_road_state_version < 0:
        raise ValueError("Invalid road version")
    if now.utcoffset() is None or now < candidates.context.test_clock:
        raise ValueError("Invalid simulation clock")

    facilities = {c.facility_id: c for c in candidates.candidates}
    if len(facilities) != len(candidates.candidates):
        raise ValueError("Duplicate candidate facility")

    ids = Counter(r.route_id for r in routes.routes)
    failed = {f.facility_id for f in routes.failures}
    if not failed <= facilities.keys():
        raise ValueError("Failure outside candidate set")
    accepted = {f: [] for f in facilities}
    excluded = []

    # Hard constraints before ETA optimization.
    for route in routes.routes:
        facility = facilities.get(route.facility_id)
        reasons = []
        if facility is None:
            reasons.append("UNKNOWN_FACILITY")
        elif (route.geometry[0] != candidates.origin
              or route.geometry[-1] != facility.location):
            reasons.append("ENDPOINT_MISMATCH")
        if ids[route.route_id] != 1:
            reasons.append("DUPLICATE_ROUTE_ID")
        if route.facility_id in failed:
            reasons.append("PROVIDER_FAILURE")
        if route.road_state_version != current_road_state_version:
            reasons.append("STALE_ROAD_VERSION")
        if route.valid_until <= now:
            reasons.append("EXPIRED_ROUTE")

        if reasons:
            excluded.append({"facility_id": route.facility_id,
                             "route_id": route.route_id, "reasons": reasons})
        else:
            accepted[route.facility_id].append(route)

    # Fastest eligible route per facility; route ID breaks equal-ETA ties.
    decisions = []
    for facility_id, options in sorted(accepted.items()):
        options.sort(key=lambda r: (r.eta_s, r.route_id))
        best = options[0] if options else None
        decisions.append({
            "facility_id": facility_id,
            "state": "proposed" if best else "hold",
            "selected_route_id": best.route_id if best else None,
            "reason": "Lowest valid ETA" if best else "No eligible route",
            "alternatives": [r.model_dump(mode="json") for r in options],
        })

    return {
        "simulated": True,
        "context": candidates.context.model_dump(mode="json"),
        "road_state_version": current_road_state_version,
        "now": now.isoformat(),
        "state": "proposed" if any(d["selected_route_id"] for d in decisions) else "hold",
        "decisions": decisions,
        "excluded": excluded,
        "provider_failures": [f.model_dump(mode="json") for f in routes.failures],
    }
