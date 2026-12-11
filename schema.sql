-- Local PostgreSQL schema, NOT the Integration Hub database.
BEGIN;
CREATE TABLE IF NOT EXISTS hospitals (
 facility_id text PRIMARY KEY, name text NOT NULL, latitude double precision CHECK(latitude BETWEEN -90 AND 90), longitude double precision CHECK(longitude BETWEEN -180 AND 180), facility_group text NOT NULL, critical_kw numeric CHECK(critical_kw >= 0), source_ref text NOT NULL, simulated boolean NOT NULL CHECK(simulated)
);
CREATE TABLE IF NOT EXISTS hospital_resources (
 facility_id text REFERENCES hospitals, resource_type text, total integer NOT NULL CHECK(total >= 0), available integer NOT NULL CHECK(available BETWEEN 0 AND total), observed_at timestamptz NOT NULL, source_ref text NOT NULL, PRIMARY KEY(facility_id,resource_type)
);
CREATE TABLE IF NOT EXISTS hospital_status (
 facility_id text PRIMARY KEY REFERENCES hospitals, supply_state text NOT NULL CHECK(supply_state IN ('available','limited','unavailable','unknown')), backup_state text NOT NULL CHECK(backup_state IN ('available','unavailable','unknown')), available_kw numeric CHECK(available_kw >= 0), readiness text NOT NULL, observed_at timestamptz NOT NULL, valid_until timestamptz NOT NULL CHECK(valid_until >= observed_at), source_ref text NOT NULL
);
CREATE TABLE IF NOT EXISTS hospital_history (
 facility_id text REFERENCES hospitals, observed_at timestamptz, total_beds integer NOT NULL CHECK(total_beds > 0), occupied_start integer NOT NULL CHECK(occupied_start BETWEEN 0 AND total_beds), admissions integer NOT NULL CHECK(admissions >= 0), discharges integer NOT NULL CHECK(discharges >= 0), occupied_end integer NOT NULL CHECK(occupied_end BETWEEN 0 AND total_beds), available_beds integer NOT NULL CHECK(available_beds = total_beds - occupied_end), occupancy_rate numeric NOT NULL CHECK(occupancy_rate BETWEEN 0 AND 1), source_ref text NOT NULL, PRIMARY KEY(facility_id,observed_at), CHECK(occupied_end = occupied_start + admissions - discharges)
);
CREATE TABLE IF NOT EXISTS medical_waste (
 pickup_id text PRIMARY KEY, facility_id text NOT NULL REFERENCES hospitals, waste_type text NOT NULL, quantity_kg numeric NOT NULL CHECK(quantity_kg > 0), containers_count integer NOT NULL CHECK(containers_count > 0), ready_at timestamptz NOT NULL, approval_ref text NOT NULL, source_ref text NOT NULL
);
CREATE TABLE IF NOT EXISTS hospital_responses (
 response_id text PRIMARY KEY, incident_id text NOT NULL, facility_id text NOT NULL REFERENCES hospitals, confirmed boolean NOT NULL, confirmed_needs jsonb NOT NULL CHECK(jsonb_typeof(confirmed_needs)='array'), response_text text NOT NULL, observed_at timestamptz NOT NULL, valid_until timestamptz NOT NULL CHECK(valid_until >= observed_at), source_ref text NOT NULL, simulated boolean NOT NULL CHECK(simulated)
);
COMMIT;
