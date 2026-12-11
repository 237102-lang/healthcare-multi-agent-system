"""Research-only solver comparison. All engines share the same feasibility model.
Priority labels are explicit synthetic group inputs, never clinical inference.
"""
from collections import Counter
from time import perf_counter_ns
from backend.agents.h3_recommendation import _eligibility, _input_problem


def prepare(data, routes, version, priorities):
    if _input_problem(data) or routes.context != data.requirements.context:
        raise ValueError('Invalid research input or mismatched context')
    if len(data.groups)>50 or len(data.snapshots)>10 or data.requirements.patient_count>500:
        raise ValueError('Research bounds: 50 groups, 10 hospitals, 500 patients')
    if any(k not in {g.group_id for g in data.groups} or v not in (0,1) for k,v in priorities.items()):
        raise ValueError('Invalid explicit priority label')
    groups=sorted(data.groups,key=lambda g:(-priorities.get(g.group_id,0),-g.patient_count,g.group_id))
    ids=Counter(r.route_id for r in routes.routes)
    failed={f.facility_id for f in routes.failures}
    valid={}; caps={}; choices={}
    for s in data.snapshots:
        rr=[r for r in routes.routes if r.facility_id==s.facility_id and ids[r.route_id]==1
            and r.road_state_version==version and r.valid_until>data.now and r.geometry[0]==data.requirements.location
            and r.geometry[-1]==s.location and r.facility_id not in failed]
        if rr: valid[s.facility_id]=min(rr,key=lambda r:(r.eta_s,r.route_id))
        caps[s.facility_id]={r.resource_type:r.available for r in s.resources if r.fresh(data.now)}
    for g in groups:
        view=data.model_copy(update={'requirements':data.requirements.model_copy(update={'care_needs':g.care_needs})})
        choices[g.group_id]=sorted([s.facility_id for s in data.snapshots if s.facility_id in valid
            and _eligibility(s,view,g.resource_demand) is None],key=lambda f:(valid[f].eta_s,f))
    return groups,caps,choices,valid


def compare(data,routes,version,priorities, node_limit=20_000, mode="all"):
    if mode not in ("all", "auto"): raise ValueError("Invalid solver mode")
    if not 1<=node_limit<=100_000: raise ValueError('Invalid search budget')
    t=perf_counter_ns(); groups,caps,choices,valid=prepare(data,routes,version,priorities)
    preparation_ms=(perf_counter_ns()-t)/1e6
    if any(r.eta_s>86400 for r in valid.values()): raise ValueError("Research ETA exceeds 24-hour bound")
    total=data.requirements.patient_count
    high_total=sum(g.patient_count*priorities.get(g.group_id,0) for g in groups)
    def objective(pairs):
        return (sum(g.patient_count for g,f in pairs),sum(g.patient_count*priorities.get(g.group_id,0) for g,f in pairs),-sum(g.patient_count*priorities.get(g.group_id,0)*valid[f].eta_s for g,f in pairs),-sum(g.patient_count*valid[f].eta_s for g,f in pairs))
    def pack(name,pairs,optimal,status,start,nodes=None):
        elapsed=(perf_counter_ns()-start)/1e6
        if pairs is None: return dict(engine=name,status=status,optimal=False,assigned=None,priority_assigned=None,priority_eta_seconds=None,patient_eta_seconds=None,elapsed_ms=elapsed,nodes=nodes,assignments=[])
        a,p,hc,c=objective(pairs)
        return dict(engine=name,status=status,optimal=optimal,assigned=a,unassigned=total-a,priority_assigned=p,priority_eta_seconds=-hc,patient_eta_seconds=-c,elapsed_ms=elapsed,nodes=nodes,
            assignments=[dict(group_id=g.group_id,facility_id=f,patients=g.patient_count,priority=priorities.get(g.group_id,0),eta_s=valid[f].eta_s,resource_demand=g.resource_demand) for g,f in pairs])
    def fits(g,f,rem): return all(rem[f].get(k,0)>=v for k,v in g.resource_demand.items())
    def move(g,f,rem,sign):
        for k,v in g.resource_demand.items(): rem[f][k]+=sign*v
    def fresh(): return {f:dict(c) for f,c in caps.items()}
    t=perf_counter_ns(); rem=fresh(); greedy=[]
    for g in groups:
        for f in choices[g.group_id]:
            if fits(g,f,rem):
                move(g,f,rem,-1); greedy.append((g,f)); break
    rows=[pack('greedy',greedy,False,'heuristic',t)]
    t=perf_counter_ns(); rem=fresh(); best=list(greedy); best_obj=objective(best); nodes=0; truncated=False
    suffix=[0]*(len(groups)+1); high=[0]*(len(groups)+1)
    for i in range(len(groups)-1,-1,-1):
        suffix[i]=suffix[i+1]+groups[i].patient_count
        high[i]=high[i+1]+groups[i].patient_count*priorities.get(groups[i].group_id,0)
    def visit(i,a,p,hc,c,pairs):
        nonlocal nodes,truncated,best,best_obj
        if nodes>=node_limit: truncated=True; return
        nodes+=1
        obj=(a,p,-hc,-c)
        if obj>best_obj: best_obj=obj; best=list(pairs)
        if i==len(groups) or (a+suffix[i],p+high[i],-hc,-c)<=best_obj: return
        g=groups[i]
        for f in choices[g.group_id]:
            if truncated: return
            if fits(g,f,rem):
                move(g,f,rem,-1); pairs.append((g,f))
                visit(i+1,a+g.patient_count,p+g.patient_count*priorities.get(g.group_id,0),hc+g.patient_count*priorities.get(g.group_id,0)*valid[f].eta_s,c+g.patient_count*valid[f].eta_s,pairs)
                pairs.pop(); move(g,f,rem,1)
        if not truncated: visit(i+1,a,p,hc,c,pairs)
    small = len(groups)<=12 and sum(map(len,choices.values()))<=48
    if mode=="all" or small:
        visit(0,0,0,0,0,[])
        rows.append(pack('branch_and_bound',best,not truncated,'budget_reached' if truncated else 'optimal',t,nodes))
    if mode=="all" or not small or not rows[-1]["optimal"]:
        t=perf_counter_ns()
        try:
            from ortools.sat.python import cp_model
        except ImportError:
            rows.append(pack('cp_sat',None,False,'dependency_unavailable',t))
        else:
            model=cp_model.CpModel()
            variables={(i,f):model.new_bool_var(f'x_{i}_{f}') for i,g in enumerate(groups) for f in choices[g.group_id]}
            for i,g in enumerate(groups): model.add(sum(variables[i,f] for f in choices[g.group_id])<=1)
            for f,capacity in caps.items():
                for k,limit in capacity.items():
                    model.add(sum(v*groups[i].resource_demand.get(k,0) for (i,ff),v in variables.items() if ff==f)<=limit)
            # Sequential lexicographic solves avoid overflowing integer coefficients.
            # A shared one-second search budget applies across the four objectives.
            count=sum(v*groups[i].patient_count for (i,f),v in variables.items())
            priority=sum(v*groups[i].patient_count*priorities.get(groups[i].group_id,0) for (i,f),v in variables.items())
            high_eta=sum(v*groups[i].patient_count*priorities.get(groups[i].group_id,0)*valid[f].eta_s for (i,f),v in variables.items())
            eta=sum(v*groups[i].patient_count*valid[f].eta_s for (i,f),v in variables.items())
            solver=cp_model.CpSolver(); solver.parameters.num_search_workers=1; solver.parameters.random_seed=42
            incumbent=list(greedy); proven=True; status='optimal'; search_start=perf_counter_ns()
            for expression in (count,priority,-high_eta,-eta):
                if isinstance(expression,int): continue
                remaining=1-(perf_counter_ns()-search_start)/1e9
                if remaining<=0: proven=False; status='budget_reached'; break
                model.maximize(expression)
                solver.parameters.max_time_in_seconds=remaining
                result=solver.solve(model)
                if result not in (cp_model.OPTIMAL,cp_model.FEASIBLE):
                    proven=False; status=solver.status_name(result).lower(); break
                pairs=[(groups[i],f) for (i,f),v in variables.items() if solver.value(v)]
                if objective(pairs)>=objective(incumbent): incumbent=pairs
                if result!=cp_model.OPTIMAL:
                    proven=False; status='budget_reached'; break
                model.add(expression==solver.value(expression))
            rows.append(pack('cp_sat',incumbent,proven,status,t))
    # Automatic dispatch chooses exact search first for small problems and CP-SAT for large ones.
    if mode=='auto' and not any(r['engine']=='branch_and_bound' for r in rows) and not rows[-1]['optimal']:
        t=perf_counter_ns(); visit(0,0,0,0,0,[])
        rows.append(pack('branch_and_bound',best,not truncated,'budget_reached' if truncated else 'optimal',t,nodes))
    valid_rows=[r for r in rows if r['assigned'] is not None]
    chosen=max(valid_rows,key=lambda r:(r['assigned'],r['priority_assigned'],-r['priority_eta_seconds'],-r['patient_eta_seconds'],r['optimal'],-r['elapsed_ms']))
    return dict(patients=total,groups=len(groups),facilities=len(caps),priority_patients=high_total,preparation_ms=preparation_ms,rows=rows,node_limit=node_limit,cp_sat_limit_seconds=1,mode=mode,selected_engine=chosen['engine'],selected_optimal=chosen['optimal'],selection_policy='Small: Branch & Bound first; large: CP-SAT first; retain best feasible incumbent, fall back to bounded search if needed.',
                objective='Maximize assigned patients; then assigned priority patients; then minimize priority-patient ETA; then minimize overall patient-weighted ETA.')
