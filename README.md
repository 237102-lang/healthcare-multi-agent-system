# Healthcare v3 — Synthetic Data Starter Pack
# حزمة البيانات الاصطناعية لفريق الرعاية الصحية

**Version 0.1 | Proposed Integration Pack v3.0 | Local development only**

All records, facilities, medical requirements, approvals, coordinates and operational outcomes are fictional. No patient identities, live services or real dispatch. The data pack is not a trained model, an implemented agent system, or evidence of joint integration tests.

جميع البيانات افتراضية ومخصصة للمشروع الجامعي. هذه الحزمة نقطة بداية للبرمجة والاختبار المحلي وليست نظامًا طبيًا حقيقيًا أو نموذجًا مدربًا أو إثباتًا لنجاح التكامل مع الفرق الأخرى.

## 1. What is included? / محتويات الحزمة

| File | Records | Purpose / الاستخدام |
|---|---:|---|
| datasets/hospitals.csv | 10 | Facility identity, coordinates, critical power demand / معلومات المستشفيات |
| datasets/hospital_resources.csv | 60 | Six resource types per facility, total and available / الموارد والسعة |
| datasets/hospital_status.csv | 10 | Baseline readiness and independent power state / الجاهزية والطاقة |
| datasets/hospital_history.csv | 21,600 | 2,160 consecutive hourly rows per hospital (90 days) / إشغال تاريخي اصطناعي |
| datasets/hospital_responses.json | 200 | Synthetic reception confirmations and refusals / ردود المستشفيات |
| datasets/hospital_responses_import.csv | 200 | Same responses for SQL import, not extra records / نسخة للاستيراد |
| datasets/medical_waste.csv | 100 | Hospital operations pickup records / النفايات الطبية التجريبية |
| mock_integrations/emergency_incidents.json | 200 | C3 verified incident examples / بلاغات الطوارئ |
| mock_integrations/ambulances.json | 5 | Local provider inventory / سيارات الإسعاف التجريبية |
| mock_integrations/energy_events.json | 30 | Power supply examples including stale and unknown backup / حالات الطاقة |
| mock_integrations/transportation_routes.json | 12 | Route, reroute, no-route and corridor task examples / المسارات |
| mock_integrations/road_events.json | 2 | Closure/reopening events / إغلاق وفتح الطرق |
| mock_integrations/phase1_expected_trace.json | 13 | Expected success lifecycle from C3 to handover / دورة الحادث |
| mock_integrations/negative_cases.json | 4 | Illustrative failed task lifecycles with preconditions / حالات فشل |
| mock_integrations/waste_responses.json | 7 | Medical-waste notice and collection task examples / خدمة جمع النفايات |
| mock_integrations/education_capacity.json | 1 | Aggregate bed capacity / إحصاء تعليمي دون بيانات مرضى |
| mock_integrations/critical_load_summaries.json | 10 | Facility critical power summaries / الأحمال الحرجة |

Other files: manifest.json, invalidation_example.json, local_plan_approval.json and local_waste_service.json. These represent expected data or provider state, not executable service implementations. All mock approvals are fictional. Rows and messages in different example files may overlap, so do not concatenate and replay the entire folder.

## 2. Agent mapping / استخدام البيانات حسب الوكيل

- H1 Intake & Assessment: emergency_incidents.json, professional synthetic needs and verification. No clinical diagnosis labels invented from text. / تحليل البلاغات المنظمة.
- H2 Hospital Monitoring: hospitals, resources, status, energy events, optional history; publishes aggregates and critical loads. / مراقبة السعة والطاقة والتنبؤ الاختياري.
- H3 Hospital Recommendation: H1 requirements, H2 resources, H4 ETA; ranking and resource constraints are implementation work. / ترتيب المستشفيات.
- H4 Ambulance Planning: mock route tasks, road updates and ambulance reservation results. / تخطيط النقل والحجز.
- H5 Preparation & Handover: reception responses, plan approval, dispatch request, invalidation, handover and waste examples. / تجهيز المستشفى والموافقات والتسليم.

## 3. Run locally / التشغيل

Python 3.10+ (standard library only; no API keys or internet required).

```bash
cd healthcare_data
python generate_data.py
python validate_data.py
```

The generator uses seed 42. Re-running replaces generated fixture files. The validator checks local IDs, resource bounds, hourly continuity, occupancy arithmetic, reference links, selected v3 payload fields, message UUIDs and example task lifecycles. The saved validation_report.txt records the checks run during packaging. It does not prove medical correctness, full schema conformance or partner acceptance.

الكود يعيد إنتاج نفس البيانات. الفحص يتحقق من اتساقها الداخلي وبعض قواعد الرسائل فقط.

Optional PostgreSQL import (fresh empty local DB; PostgreSQL must already be installed):

```bash
createdb healthcare_demo
psql -d healthcare_demo -v ON_ERROR_STOP=1 -f schema.sql
psql -d healthcare_demo -v ON_ERROR_STOP=1 -f load_data.sql
```

SQL scripts are provided but were not executed against PostgreSQL in this environment. No external mock messages are imported into the local hospital tables. The loader is for a new empty database; it will reject duplicate primary keys on rerun.

## 4. Integration contract / معايير الربط

Source: original Smart_City_Integration.zip, 04_Healthcare.pdf pp. 1–5; 01_Shared_Technical_Reference.pdf §§2, 4, 5, 5A, 6, 9, 10; partner guide agent IDs. These PDFs label the contract as proposed; management approval is still required.

R01 Transportation and R11 Emergency are Phase 1. R08 Energy, R10 Education, R12 Waste are Phase 2. Water remains indirect through Emergency (R20 then R11); no direct R09 wire messages. The provided envelopes use v3 names and selected required fields. They are local mock fixtures, not a complete contract validator or all eight official scenario tests. No direct database sharing.

The shared source references FIX-POWER-01, FAC-DEMO-01, FIX-MEDWASTE-01, PICKUP-DEMO-01 and SEG-DEMO-01 are preserved where applicable. Other facility IDs, coordinates, route geometry, approvals, resources and incident IDs are locally assigned placeholders. GIS/Management must publish exact shared IDs, approved geometry, test clock and Hub-issued incident IDs before joint tests. The straight-line geometries are illustrative, not validated drivable routes. The additional local hospitals do not reuse FAC-DEMO-02, which the shared guide reserves for a non-critical building.

## 5. Replay guidance / تجربة البيانات

Start with FAC-DEMO-01 and HOSP-LOCAL-02 and the first incident. The phase1_expected_trace.json shows an example of verified incident → requirements → route → reserve → approved plan → dispatch by C4 → handover. H5 readiness and human approval are separate local inputs. Use a simulated clock starting 2026-12-05T10:42:00+02:00; advance to the handover timestamp before processing it. Evaluate validity against the simulated clock, not the current real time. For independent negative examples, prepare the stated preconditions before replay. For the power scenario, apply FIX-POWER-01 as an alternative to the normal baseline; unknown backup does not authorize readiness. The invalidation example is an alternative before dispatch, not a follow-up to the completed successful trace.

Mock service providers must be implemented to actually enforce reservation exclusivity, current road state, approvals, expiry, deduplication and task outcomes. The fixture responses merely describe expected outputs; do not use them to bypass checks. No live Hub calls are made by the generator.

## 6. Forecasting limitations / حدود التنبؤ

The history simulates hourly patterns with occupancy feedback and random noise. It is appropriate for testing data pipelines and demonstrating a forecasting prototype, not establishing clinical accuracy. Train/validation/test splits should be chronological, and future occupancy must not be used as an input feature. No trained model is included. Hospital resource types, counts, example data volumes and local database schema are suggested team choices, not mandated v3 fields. Future changes should be coordinated with teammates.

## Latest handoff
See [TASK1_HANDOFF.md](TASK1_HANDOFF.md) for Hub replay UI, LangGraph scaffold and GitHub delivery steps.
