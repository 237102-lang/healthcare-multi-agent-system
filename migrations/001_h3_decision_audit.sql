-- Run once as the database owner on healthcare_db. No existing tables are modified.
BEGIN;
CREATE TABLE IF NOT EXISTS h3_decision_audit (
    event_id uuid PRIMARY KEY,
    correlation_id uuid NOT NULL,
    sequence integer NOT NULL CHECK (sequence > 0),
    payload_hash text NOT NULL,
    result jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(correlation_id,sequence)
);
-- healthcare_app was previously read-only; grant writes ONLY for this audit table.
GRANT SELECT, INSERT ON h3_decision_audit TO healthcare_app;
COMMIT;
