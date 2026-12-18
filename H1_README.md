
# H1 – Hybrid AI Intake and Assessment Agent

## Overview

H1 processes simulated emergency incidents using a hybrid
architecture combining a local language model and rule-based
reasoning.

## Implemented Features

- Local LLM: Ollama with Qwen3 0.6B.
- NLP-based information extraction.
- Structured JSON output with Pydantic validation.
- Rule-based reasoning and conflict detection.
- Uncertainty handling and manual review.
- Regex fallback when the LLM fails.
- Persistent SQLite memory for assessments and sources.
- Evaluation metrics: Accuracy, Precision, Recall and F1-score.
- Compatibility with the existing shared contracts.

## Architecture

Incident -> LLM / Regex Fallback -> Validation ->
Conflict Detection -> MedicalRequirements -> Persistent Memory

## Requirements

- Python 3.11
- Pydantic
- httpx
- Ollama
- Qwen3 0.6B
- SQLite (included with Python)

## Setup

Install and start Ollama, then download the model:

    ollama pull qwen3:0.6b

No external AI API key is required.

## Shared Contract

The original agent function is preserved:

    assess(data: Incident) -> MedicalRequirements

The shared input and output models remain unchanged.

## Persistent Memory

Assessments are stored in a local SQLite database outside
the repository. The database path can be configured using
H1_MEMORY_PATH. Only synthetic simulation data should be used.

## Development Evaluation

Dataset: 8 synthetic textual reports.

| Metric | Regex | Qwen3 0.6B |
|---|---:|---:|
| Accuracy | 50.00% | 50.00% |
| Precision | 100.00% | 77.27% |
| Recall | 52.63% | 89.47% |
| F1-score | 68.97% | 82.93% |
| Ambiguity Accuracy | 75.00% | 87.50% |
| Execution Time | 0.06s | 201.53s |

## Holdout Evaluation

Dataset: 6 additional synthetic textual reports.

| Metric | Regex | Hybrid H1 |
|---|---:|---:|
| Accuracy | 66.67% | 33.33% |
| Precision | 92.31% | 84.62% |
| Recall | 80.00% | 73.33% |
| F1-score | 85.71% | 78.57% |
| Ambiguity Accuracy | 66.67% | 50.00% |
| Execution Time | 0.02s | 118.83s |

## Testing

Run all local tests:

    python -m pytest tests -v

Results:
- 336 local project tests passed.
- 6 dedicated hybrid tests passed.
- 200 synthetic incidents processed successfully.

The automated tests use mocked model responses where
appropriate. Live extraction evaluation is reported separately.

## Limitations

Qwen3 0.6B was selected due to the available 4 GB RAM.

The LLM improved recall and F1 on the development dataset,
but the Regex baseline outperformed the hybrid approach on
the holdout dataset.

The small evaluation datasets limit generalization.
The model may omit or incorrectly extract information.
Validation and human review are necessary.

This system is intended for academic simulation, not
autonomous medical diagnosis or clinical decision-making.
