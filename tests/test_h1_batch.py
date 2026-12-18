
import json
from pathlib import Path
from collections import Counter

from backend.schemas.internal import Incident
from backend.agents.h1_intake import assess


def test_all_incidents():

    path = Path("mock_integrations/emergency_incidents.json")

    incidents = json.loads(
        path.read_text(encoding="utf-8")
    )

    results = Counter()

    for event in incidents:

        data = Incident.model_validate({
            "context": {
                "incident_id": event["incident_id"],
                "correlation_id": event["correlation_id"],
                "scenario_id": event["scenario_id"],
                "test_clock": event["timestamp"],
                "simulated": event["simulated"]
            },
            "location": event["location"],
            "source_ref": event["message_id"],
            **event["payload"]
        })

        result = assess(data)

        assert result.context == data.context
        assert result.location == data.location
        assert result.patient_count == data.patient_count
        assert result.critical_count == data.critical_count
        assert result.source_ref == data.source_ref

        results[result.assessment_state] += 1

    assert len(incidents) == 200
    assert sum(results.values()) == 200

    print("\n===== H1 BATCH TEST RESULTS =====")
    print("Total incidents:", len(incidents))
    print("Structured:", results["structured"])
    print("Needs review:", results["needs_review"])
    print("Successfully processed:", sum(results.values()))

import pytest


@pytest.fixture(autouse=True)
def isolate_batch_memory(monkeypatch, tmp_path):

    monkeypatch.setenv(
        "H1_MEMORY_PATH",
        str(tmp_path / "batch_memory.db")
    )

