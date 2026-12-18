
import json
import pytest
from pathlib import Path

from backend.agents.h1_intake import assess
from backend.workflows.graph import STAGES, Binding, make_node


ROOT = Path(__file__).resolve().parents[1]


def load_incident():
    path = ROOT / "contracts" / "examples" / "h1_input.json"
    return json.loads(path.read_text(encoding="utf-8"))


# Test real H1 binding
def test_real_h1_binding():

    incident = load_incident()

    binding = Binding(
        lambda state: state["incident"],
        assess
    )

    node = make_node(STAGES[0], binding)

    result = node({
        "context": incident["context"],
        "incident": incident
    })

    assert result["workflow_status"] == "running"
    assert result["medical_requirements"]["patient_count"] == 2
    assert result["medical_requirements"]["assessment_state"] == "structured"


# Test workflow stops when H1 requests review
def test_real_h1_hold():

    incident = load_incident()

    incident["care_needs"] = []
    incident["report_text"] = None

    binding = Binding(
        lambda state: state["incident"],
        assess
    )

    node = make_node(STAGES[0], binding)

    result = node({
        "context": incident["context"],
        "incident": incident
    })

    assert result["workflow_status"] == "hold"
    assert result["medical_requirements"]["assessment_state"] == "needs_review"




@pytest.fixture(autouse=True)
def isolate_workflow_tests(monkeypatch, tmp_path):

    from backend.agents import h1_intake
    from backend.agents.h1_text_extractor import extract_mock

    monkeypatch.setenv(
        "H1_MEMORY_PATH",
        str(tmp_path / "test_memory.db")
    )

    monkeypatch.setattr(
        h1_intake,
        "extract_hybrid",
        lambda text: (extract_mock(text), "test_mock")
    )

