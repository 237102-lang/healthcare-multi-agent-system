
import re
from typing import Optional

from pydantic import BaseModel, Field


class ExtractedFacts(BaseModel):
    patient_count: Optional[int] = None
    critical_count: Optional[int] = None
    care_needs: list[str] = Field(default_factory=list)
    ambiguous: bool = False


# Medical vocabulary for simulated reports
MEDICAL_VOCABULARY = {
    "emergency department": "emergency_department",
    "icu bed": "icu_bed",
    "intensive care": "icu_bed",
    "emergency surgery": "emergency_surgery"
}


def extract_mock(report_text: str) -> ExtractedFacts:

    text = report_text.lower().strip()

    facts = ExtractedFacts()

    if not text:
        facts.ambiguous = True
        return facts

    # Extract total patient count
    patients = re.findall(
        r"\b(\d+)\s+(?:injured\s+)?patients?\b",
        text
    )

    if len(set(patients)) == 1:
        facts.patient_count = int(patients[0])

    elif len(set(patients)) > 1:
        facts.ambiguous = True

    # Extract critical patient count
    critical = re.findall(
        r"\b(\d+)\s+critical\s+(?:patients?|cases?)\b",
        text
    )

    if len(set(critical)) == 1:
        facts.critical_count = int(critical[0])

    elif len(set(critical)) > 1:
        facts.ambiguous = True

    # Extract explicitly requested medical services
    for phrase, service in MEDICAL_VOCABULARY.items():

        pattern = r"\b(?:requires?|needs?)\s+" + re.escape(phrase) + r"\b"

        if re.search(pattern, text):
            if service not in facts.care_needs:
                facts.care_needs.append(service)

    # Flag uncertain or negative statements
    uncertain_words = [
        "maybe",
        "unknown",
        "unclear",
        "possibly",
        "unconfirmed",
        "not sure",
        "not",
        "no"
    ]

    for word in uncertain_words:
        if re.search(r"\b" + re.escape(word) + r"\b", text):
            facts.ambiguous = True

    # Check inconsistent extracted counts
    if (
        facts.patient_count is not None
        and facts.critical_count is not None
        and facts.critical_count > facts.patient_count
    ):
        facts.ambiguous = True

    if facts.patient_count is None:
        facts.ambiguous = True

    return facts
