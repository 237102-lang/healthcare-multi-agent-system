"""Authenticated local event ingress with optional PostgreSQL decision audit.
Synthetic evidence only. This is not an official Hub endpoint or dispatch service.
"""
import os
import json
import hashlib
from hmac import compare_digest
from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Header, HTTPException, Depends
from pydantic import Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from backend.schemas.internal import Model, CandidateInput, RouteSet, RankingInput, Count, Positive
from backend.agents.h3_recommendation import select_candidates, rank_hospitals

router=APIRouter(prefix='/h3/events',tags=['H3 local event ingress'])

class EvidenceEvent(Model):
    event_id: UUID
    sequence: Positive
    source: Literal['H1','H2','H4','coordinator']
    inputs: CandidateInput
    routes: RouteSet
    road_version: Count
    @model_validator(mode='after')
    def validate_context(self):
        if self.inputs.requirements.context != self.routes.context:
            raise ValueError('Event context mismatch')
        if len(self.inputs.snapshots)>10 or len(self.inputs.groups)>50 or self.inputs.requirements.patient_count>500 or len(self.routes.routes)>100 or len(self.routes.failures)>100:
            raise ValueError('Event exceeds local research bounds')
        return self


def payload_hash(event):
    return hashlib.sha256(json.dumps(event.model_dump(mode='json'),sort_keys=True,separators=(',',':')).encode()).hexdigest()


def transition(event, previous=None):
    """Full-state updates from a trusted coordinator, ordered per incident correlation."""
    if previous is None:
        if event.sequence!=1: raise ValueError('First sequence must be 1')
    else:
        old=EvidenceEvent.model_validate(previous['evidence'])
        if event.sequence!=old.sequence+1: raise ValueError('Unexpected event sequence')
        if event.inputs.requirements.context!=old.inputs.requirements.context: raise ValueError('Incident context changed')
        if event.inputs.now<old.inputs.now or event.road_version<old.road_version: raise ValueError('Stale clock or road version')
        # Keep high-water marks even when a facility is temporarily removed.
        highwater=previous['snapshot_highwater']
        for snapshot in event.inputs.snapshots:
            prior=highwater.get(snapshot.facility_id)
            if prior and (snapshot.snapshot_version<prior['snapshot_version'] or (snapshot.snapshot_version==prior['snapshot_version'] and snapshot.model_dump(mode='json')!=prior)):
                raise ValueError('Stale or modified same-version snapshot')
    candidates=select_candidates(event.inputs)
    ids={x.facility_id for x in candidates.candidates}
    routes=event.routes.model_copy(update={'routes':[r for r in event.routes.routes if r.facility_id in ids]})
    rec=rank_hospitals(RankingInput(inputs=event.inputs,candidates=candidates,routes=routes,current_road_state_version=event.road_version))
    selected=rec.allocations[0].facility_id if rec.allocations else None
    highwater=dict(previous['snapshot_highwater']) if previous else {}
    highwater.update({s.facility_id:s.model_dump(mode='json') for s in event.inputs.snapshots})
    if len(highwater)>100: raise ValueError('Too many distinct facilities in one event stream')
    return dict(event_id=str(event.event_id),sequence=event.sequence,source=event.source,previous=previous['selected'] if previous else None,selected=selected,decision=rec.decision_state,recommendation=rec.model_dump(mode='json'),evidence=event.model_dump(mode='json'),snapshot_highwater=highwater,simulated=True,sent_to_hub=False)


def authorize(x_h3_event_token: str | None=Header(default=None)):
    expected=os.getenv('H3_EVENT_TOKEN')
    if not expected or len(expected)<32: raise HTTPException(503,'H3 event ingress disabled; configure a local token')
    if not x_h3_event_token or not compare_digest(expected.encode(),x_h3_event_token.encode()): raise HTTPException(401,'Invalid H3 event token')


def persist(event):
    # Lazy import: normal simulation APIs require no new DB grants.
    from backend.database import engine
    cid=str(event.inputs.requirements.context.correlation_id)
    eid=str(event.event_id); digest=payload_hash(event)
    with engine.begin() as conn:
        # Serialize updates to one correlation across concurrent workers.
        conn.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:cid, 0))'),{'cid':cid})
        duplicate=conn.execute(text('SELECT payload_hash, result FROM h3_decision_audit WHERE event_id=CAST(:eid AS uuid)'),{'eid':eid}).mappings().first()
        if duplicate:
            if duplicate['payload_hash']!=digest: raise ValueError('Event ID reused with different payload')
            return {**duplicate['result'],'persisted':True,'duplicate':True}
        previous=conn.execute(text('SELECT result FROM h3_decision_audit WHERE correlation_id=CAST(:cid AS uuid) ORDER BY sequence DESC LIMIT 1'),{'cid':cid}).scalar_one_or_none()
        result=transition(event,previous)
        conn.execute(text('INSERT INTO h3_decision_audit(event_id,correlation_id,sequence,payload_hash,result) VALUES(CAST(:eid AS uuid),CAST(:cid AS uuid),:seq,:digest,CAST(:result AS jsonb))'),{'eid':eid,'cid':cid,'seq':event.sequence,'digest':digest,'result':json.dumps(result)})
        return {**result,'persisted':True,'duplicate':False}

@router.post('',dependencies=[Depends(authorize)])
def receive(event: EvidenceEvent):
    try: return persist(event)
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    except SQLAlchemyError as exc: raise HTTPException(503,'Decision audit unavailable; check migration and DB grants. No event committed.') from exc

@router.get('/history/{correlation_id}',dependencies=[Depends(authorize)])
def history(correlation_id: UUID):
    from backend.database import engine
    try:
        with engine.connect() as conn:
            rows=conn.execute(text('SELECT result FROM h3_decision_audit WHERE correlation_id=CAST(:cid AS uuid) ORDER BY sequence DESC LIMIT 100'),{'cid':str(correlation_id)}).scalars().all()
        return {'history':list(reversed(rows)),'limit':100,'simulated':True,'sent_to_hub':False}
    except SQLAlchemyError as exc: raise HTTPException(503,'Decision audit unavailable') from exc
