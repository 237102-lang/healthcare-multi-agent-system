"""Evidence adapter boundary for H4; the default implementation is local replay."""
import json
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[2]


def load_mock_data(filename):
    return json.loads((ROOT / "mock_integrations" / filename).read_text(encoding="utf-8"))


class H4Provider(Protocol):
    def route_messages(self) -> list[dict]: ...
    def reservation_messages(self) -> list[dict]: ...
    def capacities(self) -> list[dict]: ...
    def reservation_bindings(self) -> list[dict]: ...
    def road_events(self) -> list[dict]: ...


class MockH4Provider:
    """Fixtures are isolated here. A partner adapter can supply the same evidence."""
    def __init__(self, loader=load_mock_data):
        self.load = loader

    def route_messages(self):
        return self.load("transportation_routes.json")

    def reservation_messages(self):
        return self.load("phase1_expected_trace.json")

    def capacities(self):
        return self.load("ambulance_capacity.json")

    def reservation_bindings(self):
        return self.load("h4_reservation_bindings.json")

    def road_events(self):
        return self.load("road_events.json")
