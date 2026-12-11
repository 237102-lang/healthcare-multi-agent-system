import json
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator, FormatChecker
ROOT=Path(__file__).resolve().parents[1]
# Check the existing expected trace, road, energy, corridor and waste fixtures where schema applies.
# Do not treat duplicated examples in separate files as a single replay.
CASES=[]
for name in ['phase1_expected_trace','transportation_routes','road_events','energy_events','waste_responses','critical_load_summaries','education_capacity','invalidation_example','emergency_incidents']:
    ms=json.loads((ROOT/'mock_integrations'/f'{name}.json').read_text())
    for m in ms if isinstance(ms,list) else [ms]:
        kind=m['message_type']; key=m.get('event_type',m['payload'].get('task_type'))
        suffix={'event':'event','task_request':'request'}.get(kind,'completed' if kind=='task_status' and m.get('status')=='completed' else None)
        if suffix:
            path=ROOT/'contracts/hub_payloads'/f'{key}.{suffix}.schema.json'
            if path.exists(): CASES.append((name,m,path))
@pytest.mark.parametrize('name,message,path',CASES,ids=[f'{n}-{i}' for i,(n,_,_) in enumerate(CASES)])
def test_fixture_payload(name,message,path):
    Draft202012Validator(json.loads(path.read_text()),format_checker=FormatChecker()).validate(message['payload'])
