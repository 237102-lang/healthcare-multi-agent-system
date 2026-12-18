
import json
import os
import sqlite3

from pathlib import Path
from datetime import datetime, timezone
from contextlib import closing


def memory_path():

    default_dir = Path(
        os.getenv("LOCALAPPDATA", str(Path.home()))
    ) / "MedCityAI"

    path = Path(
        os.getenv(
            "H1_MEMORY_PATH",
            str(default_dir / "h1_memory.db")
        )
    )

    path.parent.mkdir(parents=True, exist_ok=True)

    return path


def init_memory():

    with closing(sqlite3.connect(memory_path())) as conn:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS assessments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    extraction_method TEXT NOT NULL,
                    assessment_state TEXT NOT NULL,
                    input_json TEXT NOT NULL,
                    output_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)


def save_assessment(data, result, extraction_method):

    init_memory()

    with closing(sqlite3.connect(memory_path())) as conn:
        with conn:
            conn.execute("""
                INSERT INTO assessments (
                    incident_id,
                    source_ref,
                    extraction_method,
                    assessment_state,
                    input_json,
                    output_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                data.context.incident_id,
                data.source_ref,
                extraction_method,
                result.assessment_state,
                data.model_dump_json(),
                result.model_dump_json(),
                datetime.now(timezone.utc).isoformat()
            ))


def get_assessments():

    init_memory()

    with closing(sqlite3.connect(memory_path())) as conn:

        conn.row_factory = sqlite3.Row

        rows = conn.execute("""
            SELECT * FROM assessments
            ORDER BY id DESC
        """).fetchall()

        return [dict(row) for row in rows]
