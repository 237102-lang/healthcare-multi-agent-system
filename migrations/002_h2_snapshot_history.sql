-- Optional, additive local migration. Apply explicitly to the chosen database.
BEGIN;
CREATE TABLE IF NOT EXISTS h2_snapshot_history (
    facility_id text NOT NULL REFERENCES hospitals(facility_id),
    snapshot_version integer NOT NULL CHECK (snapshot_version > 0),
    snapshot json NOT NULL,
    last_checked_at text NOT NULL,
    PRIMARY KEY (facility_id, snapshot_version)
);
COMMIT;
