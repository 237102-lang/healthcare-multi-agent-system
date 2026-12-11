-- Run from healthcare_data/ with psql in a NEW empty local database.
\set ON_ERROR_STOP on
BEGIN;
\copy hospitals FROM 'datasets/hospitals.csv' WITH (FORMAT csv, HEADER true)
\copy hospital_resources FROM 'datasets/hospital_resources.csv' WITH (FORMAT csv, HEADER true)
\copy hospital_status FROM 'datasets/hospital_status.csv' WITH (FORMAT csv, HEADER true)
\copy hospital_history FROM 'datasets/hospital_history.csv' WITH (FORMAT csv, HEADER true)
\copy medical_waste FROM 'datasets/medical_waste.csv' WITH (FORMAT csv, HEADER true)
\copy hospital_responses FROM 'datasets/hospital_responses_import.csv' WITH (FORMAT csv, HEADER true)
COMMIT;
