"""Explainable advisory risk for H2, not a clinical score or an eligibility gate.

A deterministic policy combines fresh confirmed evidence with separately timed ML
signals. No prediction changes readiness, resources, versions or service evidence.
"""
from datetime import timedelta
from typing import Literal
from pydantic import Field, StrictBool, model_validator
from backend.schemas.internal import HospitalSnapshot, Model, Forecast, Ratio, Str, Time


class ForecastSignal(Forecast):
    facility_id: Str
    target_at: Time

    @model_validator(mode='after')
    def check_horizon(self):
        if self.horizon_minutes != 60 or self.target_at != self.predicted_at + timedelta(minutes=60):
            raise ValueError('Expected one-hour forecast')
        return self


class AnomalySignal(Model):
    facility_id: Str
    observed_at: Time
    model_ref: Str
    anomaly_score: Ratio
    threshold: Ratio
    flagged: StrictBool
    advisory_only: Literal[True]

    @model_validator(mode='after')
    def check_flag(self):
        if self.flagged != (self.anomaly_score > self.threshold):
            raise ValueError('Inconsistent anomaly flag')
        return self


def assess_risk(snapshot: HospitalSnapshot, forecast=None, anomaly=None) -> dict:
    """Assess at snapshot.test_clock. Score 0..100 is ordinal, not probability.

    Capacity 0..30, forecast 0..30, anomaly 0..20, power 0..20.
    Readiness and missing confirmed capacity impose conservative floors; missing
    ML evidence is explicitly reported and never counted as a negative result.
    """
    s = HospitalSnapshot.model_validate(snapshot.model_dump(mode='python'))
    now = s.test_clock
    factors = dict(capacity=0, forecast=0, anomaly=0, power=0)
    reasons, missing = [], []
    floor = 0
    if s.readiness == 'unavailable':
        floor = 90
        reasons.append('CONFIRMED_UNAVAILABLE')
    elif s.readiness == 'uncertain':
        floor = 60
        reasons.append('READINESS_UNCERTAIN')
    bed = next((r for r in s.resources if r.resource_type == 'general_bed'), None)
    current = None
    if bed is None or not bed.fresh(now) or bed.total == 0:
        missing.append('CURRENT_GENERAL_BED_CAPACITY')
        floor = max(floor, 60)
    else:
        current = 1 - bed.available / bed.total
        factors['capacity'] = round(30 * min(1, max(0, (current-.70)/.30)))
        if current >= .85:
            reasons.append('HIGH_CURRENT_OCCUPANCY')
    depleted = sorted(r.resource_type for r in s.resources if r.fresh(now) and r.available == 0)
    if depleted:
        factors['capacity'] = max(factors['capacity'], 15)
        reasons.extend('RESOURCE_DEPLETED:'+r for r in depleted)
    if any(not r.fresh(now) for r in s.resources) or not s.resources:
        missing.append('CURRENT_RESOURCE_EVIDENCE')
        floor = max(floor, 60)
    if not s.services or any(not r.fresh(now) for r in s.services):
        missing.append('CURRENT_SERVICE_EVIDENCE')
        floor = max(floor, 60)
    p = s.power
    if not p.fresh(now) or p.available_kw is None or p.supply_state == 'unknown':
        missing.append('CURRENT_POWER_EVIDENCE')
        floor = max(floor, 60)
        factors['power'] = 20
    elif p.available_kw < s.critical_kw or (p.supply_state != 'available' and p.backup_state != 'available'):
        factors['power'] = 20
        floor = max(floor, 60)
        reasons.append('POWER_NOT_CONFIRMED_SUFFICIENT')
    elif p.supply_state != 'available':
        factors['power'] = 12
        reasons.append('BACKUP_DEPENDENT')
    elif s.critical_kw > 0 and p.available_kw < 1.2*s.critical_kw:
        factors['power'] = 8
        reasons.append('LOW_POWER_MARGIN')

    f = ForecastSignal.model_validate(forecast) if forecast is not None else None
    if f is not None and f.facility_id != s.facility_id:
        raise ValueError('Forecast facility mismatch')
    if f is None or not f.predicted_at <= now < f.target_at:
        missing.append('CURRENT_FORECAST')
        f = None
    else:
        factors['forecast'] = round(30 * min(1,max(0,(f.occupancy_rate-.70)/.30)))
        if f.occupancy_rate >= .85:
            reasons.append('PREDICTED_HIGH_OCCUPANCY')
        if f.occupancy_rate >= .95:
            floor = max(floor, 60)
            reasons.append('PREDICTED_NEAR_FULL')

    a = AnomalySignal.model_validate(anomaly) if anomaly is not None else None
    if a is not None and a.facility_id != s.facility_id:
        raise ValueError('Anomaly facility mismatch')
    if a is None or not a.observed_at <= now < a.observed_at + timedelta(hours=1):
        missing.append('CURRENT_ANOMALY_SIGNAL')
        a = None
    elif a.flagged:
        factors['anomaly'] = 20
        reasons.append('ML_ANOMALY_REVIEW')
        floor = max(floor, 30)

    score = max(floor, sum(factors.values()))
    level = 'critical' if score >= 80 else 'high' if score >= 60 else 'elevated' if score >= 30 else 'low'
    # A low numerical score without ML coverage is not a confirmed low predictive risk.
    predictive_complete = f is not None and a is not None
    if not predictive_complete and level == 'low':
        level = 'indeterminate'
    return dict(facility_id=s.facility_id, snapshot_version=s.snapshot_version,
                evaluated_at=now.isoformat(), confirmed_readiness=s.readiness,
                current_occupancy=current, forecast=f.model_dump(mode='json') if f else None,
                anomaly=a.model_dump(mode='json') if a else None, factors=factors,
                score_floor=floor, score=score, risk_level=level, reasons=reasons,
                missing_evidence=missing, predictive_complete=predictive_complete,
                advisory_only=True, simulated=True)
