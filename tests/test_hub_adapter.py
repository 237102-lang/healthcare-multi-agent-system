import copy,json
from pathlib import Path
import httpx,pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.hub_adapter import HubClient,ReplayLedger,router,validate_message
ROOT=Path(__file__).resolve().parents[1]
TRACE=json.loads((ROOT/'mock_integrations/phase1_expected_trace.json').read_text())
def test_replay():
    ledger=ReplayLedger()
    for m in TRACE: assert ledger.accept(m)=='accepted'
    assert len(ledger.messages)==13 and len(ledger.tasks)==3
    assert all(x[1]=='completed' for x in ledger.tasks.values())
    assert ledger.accept(TRACE[0])=='duplicate'
    bad=copy.deepcopy(TRACE[0]); bad['payload']['patient_count']=3
    with pytest.raises(ValueError,match='Conflicting'): ledger.accept(bad)
def test_wrong_direction():
    m=copy.deepcopy(TRACE[0]); m['source_agent_id']='healthcare.intake-assessment'
    with pytest.raises(ValueError,match='Wrong source'): validate_message(m)
def test_missing_ack():
    ledger=ReplayLedger(); ledger.accept(TRACE[2])
    with pytest.raises(ValueError,match='without accepted'): ledger.accept(TRACE[4])
def test_bad_payload():
    m=copy.deepcopy(TRACE[0]); del m['payload']['patient_count']
    with pytest.raises(ValueError,match='Payload'): validate_message(m)
def test_http_client():
    def handler(req):
        assert req.headers['X-API-Key']=='fake-test-key'
        if req.method=='GET': return httpx.Response(200,json={'items':[TRACE[0]],'next_cursor':'opaque'})
        m=json.loads(req.content)
        if req.url.path=='/v1/agents': return httpx.Response(200,json={'agent_id':m['agent_id'],'registered':True})
        assert req.url.path=='/v1/events'; return httpx.Response(202,json={'message_id':m['message_id'],'accepted':True})
    c=HubClient('https://hub.invalid','fake-test-key',{'R11'},transport=httpx.MockTransport(handler))
    try:
        assert c.register('healthcare.intake-assessment','H1','assessment')['registered']
        assert c.send(TRACE[1])['accepted']
        assert c.poll()['next_cursor']=='opaque'
        with pytest.raises(ValueError): c.send(TRACE[0])
        with pytest.raises(ValueError): c.send(TRACE[2])
    finally: c.close()
def test_routes():
    app=FastAPI(); app.include_router(router); c=TestClient(app)
    assert c.get('/hub/status').json()['hub_connected'] is False
    assert c.post('/hub/replay').json()['messages']==13
    assert c.post('/hub/validate',json=TRACE[0]).json()['sent'] is False
    assert c.post('/hub/validate',json={}).status_code==400
