
import json
from pathlib import Path

import httpx
import pytest

from backend.agents import h1_llm
from backend.agents.h1_llm import LLMExtraction
from backend.agents.h1_intake import assess
from backend.agents.h1_memory import get_assessments
from backend.agents.h1_text_extractor import extract_hybrid
from backend.schemas.internal import Incident


@pytest.fixture(autouse=True)
def isolated_memory(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "H1_MEMORY_PATH",
        str(tmp_path / "test_memory.db")
    )


@pytest.fixture
def incident_data():

    path = Path("contracts/examples/h1_input.json")

    return json.loads(
        path.read_text(encoding="utf-8")
    )


# Test 1: Successful LLM extraction
def test_llm_success(monkeypatch):

    monkeypatch.setattr(
        h1_llm,
        "extract_llm",
        lambda text: LLMExtraction(
            patient_count=5,
            critical_count=2,
            care_needs=["icu_bed"],
            ambiguous=False
        )
    )

    facts, method = extract_hybrid(
        "There are 5 patients and 2 critical cases. "
        "They need intensive care."
    )

    assert method == "llm"
    assert facts.patient_count == 5
    assert facts.critical_count == 2
    assert facts.care_needs == ["icu_bed"]
    assert facts.ambiguous is False


# Test 2: Detect invented medical needs
def test_hallucinated_needs(monkeypatch):

    monkeypatch.setattr(
        h1_llm,
        "extract_llm",
        lambda text: LLMExtraction(
            patient_count=5,
            critical_count=None,
            care_needs=["emergency_surgery"],
            ambiguous=False
        )
    )

    facts, method = extract_hybrid(
        "Maybe there are 5 patients."
    )

    assert facts.care_needs == []
    assert facts.ambiguous is True


# Test 3: Regex fallback
def test_regex_fallback(monkeypatch):

    def unavailable(text):
        raise httpx.ReadTimeout("Simulated LLM timeout")

    monkeypatch.setattr(
        h1_llm,
        "extract_llm",
        unavailable
    )

    facts, method = extract_hybrid(
        "There are 5 patients and 2 critical cases. "
        "They need intensive care."
    )

    assert method == "regex_fallback"
    assert facts.patient_count == 5
    assert facts.ambiguous is True


# Test 4: Conflicting reports
def test_hybrid_conflict(monkeypatch, incident_data):

    monkeypatch.setattr(
        h1_llm,
        "extract_llm",
        lambda text: LLMExtraction(
            patient_count=5,
            critical_count=1,
            care_needs=["icu_bed"],
            ambiguous=False
        )
    )

    incident_data["report_text"] = (
        "There are 5 patients and 1 critical case. "
        "They need intensive care."
    )

    result = assess(
        Incident.model_validate(incident_data)
    )

    assert result.assessment_state == "needs_review"
    assert (
        "Patient count conflicts with report text"
        in result.review_reasons
    )


# Test 5: Persistent memory
def test_persistent_memory(incident_data):

    incident_data["report_text"] = None

    result = assess(
        Incident.model_validate(incident_data)
    )

    saved = get_assessments()

    assert len(saved) == 1
    assert saved[0]["assessment_state"] == result.assessment_state
    assert saved[0]["source_ref"] == incident_data["source_ref"]
    assert saved[0]["extraction_method"] == "structured_input"


# Test 6: Fallback requires manual review
def test_fallback_requires_review(monkeypatch, incident_data):

    def unavailable(text):
        raise httpx.ReadTimeout("Simulated timeout")

    monkeypatch.setattr(
        h1_llm,
        "extract_llm",
        unavailable
    )

    result = assess(
        Incident.model_validate(incident_data)
    )

    saved = get_assessments()

    assert result.assessment_state == "needs_review"
    assert saved[0]["extraction_method"] == "regex_fallback"
