"""Read-only local R08/R10 preview. No sends, no DB mutations."""
import argparse
from csv import DictReader
from datetime import datetime
import json
from pathlib import Path

from backend.agents.h2_partner_events import build_partner_events, load_critical_evidence
from backend.agents.h2_sources import ROOT, TABLES, build_snapshots, demo_services


def read_rows(root, engine=None):
    if engine is None:
        result = []
        for name in TABLES:
            with (Path(root)/'datasets'/f'{name}.csv').open(encoding='utf-8-sig', newline='') as f:
                result.append(list(DictReader(f)))
        return result
    from sqlalchemy import text
    with engine.connect() as conn:
        if conn.dialect.name == 'postgresql':
            conn = conn.execution_options(isolation_level='REPEATABLE READ')
        with conn.begin():
            return [[dict(r) for r in conn.execute(text(f'SELECT * FROM {name}')).mappings()] for name in TABLES]


def preview(now, *, root=ROOT, engine=None, use_demo_services=False):
    rows = read_rows(root, engine)
    snapshots = build_snapshots(*rows, now=now, services=demo_services(root) if use_demo_services else {})
    roster = {r['facility_id']:r['facility_group'] for r in rows[0]}
    evidence = load_critical_evidence(json.loads((Path(root)/'mock_integrations/critical_load_summaries.json').read_text(encoding='utf-8')))
    return build_partner_events(snapshots, roster=roster, critical_evidence=evidence, now=now)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', choices=['csv','db'], default='csv')
    p.add_argument('--clock', required=True)
    p.add_argument('--demo-services', action='store_true')
    p.add_argument('--output', type=Path, help='Optional new JSON file, never overwritten')
    a = p.parse_args()
    now = datetime.fromisoformat(a.clock.replace('Z','+00:00'))
    engine = None
    if a.source == 'db':
        from backend.database import engine
    result = preview(now, engine=engine, use_demo_services=a.demo_services)
    for m in result['events']:
        x = m['payload']
        if m['relationship_id'] == 'R08': print('R08', x['facility_id'], f"critical_kw={x['critical_kw']:g}")
        else: print('R10', x['facility_group'], 'available_beds='+str(x['available_beds']), 'observed')
    for s in result['suppressed']: print('SUPPRESSED', json.dumps(s,sort_keys=True))
    print('R08:', sum(m['relationship_id']=='R08' for m in result['events']), '| R10:', sum(m['relationship_id']=='R10' for m in result['events']), '| Suppressed:', len(result['suppressed']))
    if a.output:
        with a.output.open('x',encoding='utf-8') as f: json.dump(result,f,indent=2,allow_nan=False)
        print('Saved local preview:', a.output)
    print('LOCAL CONTRACT PREVIEW | No external sending | No persistence')


if __name__ == '__main__':
    main()
