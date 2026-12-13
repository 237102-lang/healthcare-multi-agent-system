
from backend.agents.h1_text_extractor import extract_mock


# Test 1: Clear medical report
def test_clear_report():

    text = (
        "There are 5 patients and 2 critical cases. "
        "They need intensive care and need emergency surgery."
    )

    result = extract_mock(text)

    assert result.patient_count == 5
    assert result.critical_count == 2
    assert "icu_bed" in result.care_needs
    assert "emergency_surgery" in result.care_needs
    assert result.ambiguous is False


# Test 2: Ambiguous report
def test_ambiguous_report():

    result = extract_mock(
        "Maybe there are 5 patients."
    )

    assert result.ambiguous is True


# Test 3: Conflicting patient counts
def test_conflicting_counts():

    result = extract_mock(
        "There are 5 patients. There are 8 patients."
    )

    assert result.ambiguous is True


# Test 4: Invalid critical count
def test_invalid_critical_count():

    result = extract_mock(
        "There are 2 patients and 5 critical cases."
    )

    assert result.ambiguous is True


# Test 5: Empty report
def test_empty_report():

    result = extract_mock("")

    assert result.patient_count is None
    assert result.care_needs == []
    assert result.ambiguous is True


# Test 6: No invented medical needs
def test_no_invented_needs():

    result = extract_mock(
        "There are 3 patients."
    )

    assert result.patient_count == 3
    assert result.care_needs == []
    assert result.critical_count is None
