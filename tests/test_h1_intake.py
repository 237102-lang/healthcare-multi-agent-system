
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas.internal import Incident
from backend.agents.h1_intake import assess


@pytest.fixture
def incident_data():
    path = Path("contracts/examples/h1_input.json")
    return json.loads(path.read_text(encoding="utf-8"))


# Test 1: Valid incident
def test_valid_incident(incident_data):
    data = Incident.model_validate(incident_data)
    result = assess(data)

    assert result.assessment_state == "structured"
    assert result.review_reasons == []
    assert result.context == data.context
    assert result.location == data.location
    assert result.patient_count == data.patient_count
    assert result.critical_count == data.critical_count
    assert result.care_needs == data.care_needs
    assert result.source_ref == data.source_ref


# Test 2: Invalid patient count
def test_invalid_count(incident_data):
    incident_data["patient_count"] = 2
    incident_data["critical_count"] = 5

    with pytest.raises(ValidationError):
        Incident.model_validate(incident_data)


# Test 3: Missing medical needs
def test_missing_needs(incident_data):
    incident_data["care_needs"] = []
    incident_data["report_text"] = None

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Medical needs are missing" in result.review_reasons


# Test 4: Unsupported medical needs
def test_unsupported_needs(incident_data):
    incident_data["care_needs"] = ["unknown_service"]
    incident_data["report_text"] = None

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Unsupported medical need: unknown_service" in result.review_reasons


# Test 5: Unreliable source
def test_unreliable_source(incident_data):
    incident_data["reliability"] = 0.4

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Source requires verification" in result.review_reasons


# Test 6: Conflicting information
def test_conflicting_report(incident_data):
    incident_data["report_text"] = "There are 5 patients"

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Patient count conflicts with report text" in result.review_reasons

# Test 7: Ambiguous report integration
def test_ambiguous_report_integration(incident_data):

    incident_data["report_text"] = (
        "Maybe there are 2 patients."
    )

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Report text requires manual review" in result.review_reasons


# Test 8: Conflicting critical count
def test_conflicting_critical_count(incident_data):

    incident_data["report_text"] = (
        "There are 2 patients and 2 critical cases."
    )

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Critical count conflicts with report text" in result.review_reasons


# Test 9: Conflicting medical needs
def test_conflicting_medical_needs(incident_data):

    incident_data["care_needs"] = ["emergency_department"]

    incident_data["report_text"] = (
        "There are 2 patients. They need intensive care."
    )

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "Medical need conflicts with report: icu_bed" in result.review_reasons
    assert result.care_needs == ["emergency_department"]


# Test 10: Zero patients
def test_zero_patients(incident_data):

    incident_data["patient_count"] = 0
    incident_data["critical_count"] = 0
    incident_data["report_text"] = None

    result = assess(Incident.model_validate(incident_data))

    assert result.assessment_state == "needs_review"
    assert "No patients reported" in result.review_reasons

@pytest.fixture(autouse=True)
def isolate_legacy_intake_tests(monkeypatch, tmp_path):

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
