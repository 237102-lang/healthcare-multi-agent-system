"""Generate Healthcare payload shape schemas from verified §6 catalog.
Not a full envelope/authorization/lifecycle/freshness validator."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
point={'type':'object','properties':{'lat':{'type':'number','minimum':-90,'maximum':90},'lon':{'type':'number','minimum':-180,'maximum':180}},'required':['lat','lon'],'additionalProperties':False}
stop={**point,'properties':{'stop_id':{'type':'string','minLength':1},**point['properties']},'required':['stop_id','lat','lon']}
line={'type':'object','properties':{'type':{'const':'LineString'},'coordinates':{'type':'array','minItems':2,'items':{'type':'array','minItems':2,'maxItems':2,'prefixItems':[{'type':'number','minimum':-180,'maximum':180},{'type':'number','minimum':-90,'maximum':90}]}}},'required':['type','coordinates'],'additionalProperties':False}
types={'str':{'type':'string','minLength':1},'int':{'type':'integer','minimum':0},'num':{'type':'number','minimum':0},'num_or_null':{'type':['number','null'],'minimum':0},'time':{'type':'string','format':'date-time'},'Point':point,'Stop':stop,'LineString':line}
enums={'assessment_state':['structured','needs_review'],'supply_state':['available','limited','unavailable','unknown'],'backup_state':['available','unavailable','unknown'],'data_kind':['observed','forecast'],'mode':['ambulance','repair','response','collection','delivery'],'resource_type':['ambulance','response_crew'],'reception_status':['confirmed'],'corridor_state':['review_required','not_authorized'],'collection_state':['simulated_scheduled']}
def field(t): return {'type':'array','items':field(t[:-2])} if t.endswith('[]') else dict(types[t])
def parse(txt): return dict(x.strip().split(':') for x in txt.split(';') if x.strip())
def schema(c,required,optional,task=False):
    req,opt=parse(required),parse(optional); props={k:field(v) for k,v in (req|opt).items()}
    for k,v in enums.items():
        if k in props: props[k]['enum']=v
    if 'reliability' in props: props['reliability']['maximum']=1
    if task: props['task_type']={'const':c}; req['task_type']='str'
    return {'$schema':'https://json-schema.org/draft/2020-12/schema','title':c,'type':'object','properties':props,'required':list(req),'additionalProperties':False}
for c in json.loads((ROOT/'hub_catalog_v3.json').read_text()):
    key=c['key']; task=c['kind']=='task'
    for suffix,s in [('request' if task else 'event',schema(key,c['required'],c['optional'],task))]+([('completed',schema(key,c['completed'],c['optional_result'],True))] if task else []):
        target=ROOT/'hub_payloads'/f'{key}.{suffix}.schema.json'; target.parent.mkdir(exist_ok=True); target.write_text(json.dumps(s,indent=2))
print('21 Hub payload shape schemas created')
