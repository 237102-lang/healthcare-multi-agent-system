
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

def extract_hybrid(report_text: str):

    import httpx
    from backend.agents.h1_llm import extract_llm

    try:
        facts = extract_llm(report_text)

        # Verify LLM output against the original report
        text = report_text.lower()

        aliases = {
            "icu_bed": ["icu", "intensive care"],
            "emergency_surgery": ["emergency surgery"],
            "emergency_department": ["emergency department"]
        }

        verified_needs = []

        for need in facts.care_needs:

            phrases = aliases.get(need, [])

            if any(
                re.search(r"\b" + re.escape(phrase) + r"\b", text)
                for phrase in phrases
            ):
                verified_needs.append(need)

            else:
                facts.ambiguous = True

        facts.care_needs = verified_needs

        # Cross-check counts and needs with rule-based extraction
        regex_facts = extract_mock(report_text)

        for field in ["patient_count", "critical_count"]:

            rule_value = getattr(regex_facts, field)
            llm_value = getattr(facts, field)

            if rule_value is not None and rule_value != llm_value:
                facts.ambiguous = True

        if any(
            need not in facts.care_needs
            for need in regex_facts.care_needs
        ):
            facts.ambiguous = True

        # Conservative handling of uncertainty and negation
        if re.search(
            r"\b(maybe|may|might|unknown|unclear|no|not|unconfirmed)\b",
            text
        ):
            facts.ambiguous = True


        return (
            ExtractedFacts.model_validate(facts.model_dump()),
            "llm"
        )

    except (httpx.HTTPError, ValueError, KeyError, TypeError):

        facts = extract_mock(report_text)
        facts.ambiguous = True

        return facts, "regex_fallback"

