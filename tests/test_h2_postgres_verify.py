from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import pytest
from backend import h2_postgres_verify as verify


def test_generated_schema_names_are_unique_and_safe():
    names = {verify.schema_name() for _ in range(100)}
    assert len(names) == 100
    assert all(verify.quote_schema(n) == '"' + n + '"' for n in names)


@pytest.mark.parametrize('name', ['public','hospitals','h2_verify_123','h2_verify_1234567890abcdef; DROP SCHEMA public','h2_verify_1234567890abcdef\n'])
def test_reject_nonverification_schema(name):
    with pytest.raises(ValueError):
        verify.quote_schema(name)


def test_existing_migration_extracted_without_transaction_wrappers():
    stmt = verify.migration_statement()
    assert stmt.startswith('CREATE TABLE IF NOT EXISTS h2_snapshot_history (')
    assert 'REFERENCES hospitals(facility_id)' in stmt
    assert 'PRIMARY KEY (facility_id, snapshot_version)' in stmt
    assert 'COMMIT' not in stmt


def test_race_harness_invokes_four_writers(monkeypatch):
    calls = []
    lock = Lock()
    class Store:
        def __init__(self, engine):
            assert engine == 'fake'
        def save_many(self, snapshots):
            with lock:
                calls.append(snapshots)
            return snapshots
    monkeypatch.setattr(verify, 'SnapshotStore', Store)
    assert verify.race('fake', [1,2]) == [1,2] * 4
    assert len(calls) == 4
