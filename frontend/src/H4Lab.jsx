import React, {useState} from 'react';

const scenarios = [
  ['custom', 'Custom scenario — enter your own data'],
  ['normal', 'Normal — valid route and mock reservation'],
  ['stale_road', 'Road version changed — block stale route'],
  ['insufficient_capacity', 'Insufficient ambulance capacity'],
];
const fmt = value => String(value ?? '—').replaceAll('_', ' ');
const minutes = seconds => seconds == null ? '—' : `${(seconds / 60).toFixed(2)} min`;
const newRoute = version => ({eta_s: 300, road_state_version: version, available: true, fresh: true, valid_for_s: 600});
const newAmbulance = () => ({capacity_patients: 2, pickup_eta_s: 180, available: true, fresh: true, valid_for_s: 600});
const initial = () => ({patient_count: 2, road_state_version: 1, fleet_road_state_version: 1,
  routes: [newRoute(1)], ambulances: [newAmbulance()]});

function Table({headers, rows}) {
  return <div className="table-wrap"><table>
    <thead><tr>{headers.map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
  </table>{!rows.length && <div className="empty">No matching records.</div>}</div>;
}

function NumberField({label, value, min=0, max, optional=false, onChange}) {
  return <label>{label}<input type="number" step="1" min={min} max={max} required={!optional}
    placeholder={optional ? 'Unknown' : undefined} value={value ?? ''}
    onChange={e => onChange(e.target.value === '' ? null : Number(e.target.value))}/></label>;
}
function Toggle({label, value, onChange}) {
  return <label><input type="checkbox" checked={value} onChange={e => onChange(e.target.checked)}/>{label}</label>;
}
function CustomEditor({config, change, busy}) {
  const field = (key, value) => change({...config, [key]: value});
  const edit = (key, i, name, value) => field(key, config[key].map((x,j) => j===i ? {...x,[name]:value} : x));
  const remove = (key, i) => field(key, config[key].filter((_,j) => j!==i));
  const num = (key, label, min, max) => <NumberField label={label} value={config[key]} min={min} max={max} onChange={v=>field(key,v)}/>;
  return <fieldset className="h3-custom" disabled={busy}>
    <legend>Custom synthetic scenario</legend>
    <p className="h3-note">One already selected facility. Enter new evidence in seconds. Blank optional ambulance fields mean unknown. Up to 30 routes and 30 ambulances. No reservation is created.</p>
    <div className="h3-editor-fields">
      {num('patient_count','Patients',1,1000)}
      {num('road_state_version','Current road version',0,1000000)}
      {num('fleet_road_state_version','Fleet road version',0,1000000)}
    </div>
    <div className="h3-custom-heading"><h3>Route options</h3><button type="button" className="secondary" disabled={config.routes.length>=30} onClick={()=>field('routes',[...config.routes,newRoute(config.road_state_version)])}>+ Add route</button></div>
    {config.routes.map((r,i)=><div className="h3-editor-row" key={i}>
      <div className="h3-editor-label"><strong>ROUTE-{String(i+1).padStart(2,'0')}</strong><button type="button" className="secondary" onClick={()=>remove('routes',i)}>Remove</button></div>
      <div className="h3-editor-fields">
        <NumberField label="Travel ETA (s)" value={r.eta_s} max={86400} onChange={v=>edit('routes',i,'eta_s',v)}/>
        <NumberField label="Road version" value={r.road_state_version} max={1000000} onChange={v=>edit('routes',i,'road_state_version',v)}/>
        <NumberField label="Remaining validity (s)" value={r.valid_for_s} max={86400} onChange={v=>edit('routes',i,'valid_for_s',v)}/>
      </div><div className="h3-toggles">
        <Toggle label="Available" value={r.available} onChange={v=>edit('routes',i,'available',v)}/>
        <Toggle label="Fresh evidence" value={r.fresh} onChange={v=>edit('routes',i,'fresh',v)}/>
      </div>
    </div>)}
    <div className="h3-custom-heading"><h3>Ambulance options</h3><button type="button" className="secondary" disabled={config.ambulances.length>=30} onClick={()=>field('ambulances',[...config.ambulances,newAmbulance()])}>+ Add ambulance</button></div>
    {config.ambulances.map((a,i)=><div className="h3-editor-row" key={i}>
      <div className="h3-editor-label"><strong>AMB-{String(i+1).padStart(2,'0')}</strong><button type="button" className="secondary" onClick={()=>remove('ambulances',i)}>Remove</button></div>
      <div className="h3-editor-fields">
        <NumberField label="Capacity (patients)" value={a.capacity_patients} min={1} max={1000} optional onChange={v=>edit('ambulances',i,'capacity_patients',v)}/>
        <NumberField label="Pickup ETA (s)" value={a.pickup_eta_s} max={86400} optional onChange={v=>edit('ambulances',i,'pickup_eta_s',v)}/>
        <NumberField label="Remaining validity (s)" value={a.valid_for_s} max={86400} onChange={v=>edit('ambulances',i,'valid_for_s',v)}/>
        <label>Availability<select value={a.available===null?'unknown':String(a.available)} onChange={e=>edit('ambulances',i,'available',e.target.value==='unknown'?null:e.target.value==='true')}><option value="true">Available</option><option value="false">Unavailable</option><option value="unknown">Unknown</option></select></label>
      </div><div className="h3-toggles"><Toggle label="Fresh evidence" value={a.fresh} onChange={v=>edit('ambulances',i,'fresh',v)}/></div>
    </div>)}
    <button type="button" className="secondary" onClick={()=>change(initial())}>Reset inputs</button>
  </fieldset>;
}

function Benchmark({data}) {
  return <section className="h3-chart"><h3>H4 Performance Benchmark</h3>
    <div className="hub-foundation-grid">
      <div><small>Executions</small><strong>{data.total_runs}</strong></div>
      <div><small>Correct decisions</small><strong>{data.correct}/{data.total_runs}</strong></div>
      <div><small>Success rate</small><strong>{(100*data.correct/data.total_runs).toFixed(1)}%</strong></div>
    </div>
    <Table headers={['Scenario','Mean (ms)','Median (ms)','Min (ms)','Max (ms)','Correct']} rows={data.rows.map(r=>[fmt(r.scenario),r.mean_ms.toFixed(3),r.median_ms.toFixed(3),r.min_ms.toFixed(3),r.max_ms.toFixed(3),`${r.correct}/${r.runs}`])}/>
    <p className="h3-note">Local preset benchmark. Not end-to-end or clinical validation.</p>
  </section>;
}

function Results({result}) {
  const custom = result.scenario==='custom', plan = result.transport_result?.plan;
  const comparison = result.route_comparison, transport = result.transport_comparison;
  const selected = comparison.decisions.flatMap(d=>d.alternatives).find(r=>r.route_id===result.selected_route_id);
  return <div className="h3-results" aria-live="polite">
    <div className="hub-foundation-grid">
      <div><small>Transport decision</small><strong>{result.state.toUpperCase()}</strong></div>
      <div><small>Patients</small><strong>{result.patient_count}</strong></div>
      <div><small>Road version</small><strong>{result.road_state_version}</strong></div>
      <div><small>Selected route</small><strong>{fmt(custom?result.selected_route_id:plan?.route?.route_id)}</strong></div>
      <div><small>Route ETA</small><strong>{minutes(custom?selected?.eta_s:plan?.route?.eta_s)}</strong></div>
      {custom&&<><div><small>Proposed ambulance</small><strong>{fmt(result.selected_resource_id)}</strong></div><div><small>Total ETA</small><strong>{minutes(result.total_eta_s)}</strong></div></>}
    </div>
    <p className="h3-note">{result.reason_code?`Reason: ${fmt(result.reason_code)}`:custom?'Computed proposal only. Reservation not confirmed.':'Mock reservation validated. Not dispatch approval.'}</p>
    <h3>Route decisions</h3>
    <Table headers={['Facility','Route','ETA','Score','Decision']} rows={comparison.decisions.flatMap(d=>d.alternatives.length?d.alternatives.map(r=>[d.facility_id,r.route_id,minutes(r.eta_s),d.scores?.[r.route_id]?.score?.toFixed(3) ?? '—',r.route_id===d.selected_route_id?'Selected — best weighted score':'Alternative']):[[d.facility_id,'—','—','—',d.reason]])}/>
    <h3>Excluded routes</h3>
    <Table headers={['Facility','Route','Reason']} rows={[...comparison.excluded.map(r=>[r.facility_id,r.route_id,r.reasons.map(fmt).join(', ')]),...(result.route_set?.failures??[]).map(r=>[r.facility_id,'—',fmt(r.reason_code)])]}/>
    {custom&&<><h3>Ambulance decisions</h3>{transport?<>
      <Table headers={['Ambulance','Capacity','Pickup ETA','Total ETA','Score','Decision']} rows={transport.alternatives.map(a=>[a.resource_id,a.capacity_patients,minutes(a.pickup_eta_s),minutes(a.total_eta_s),a.score?.toFixed(3) ?? '—',a.resource_id===result.selected_resource_id?'Selected — best weighted score':'Alternative'])}/>
      <h3>Excluded ambulances</h3><Table headers={['Ambulance','Capacity','Reason']} rows={transport.excluded.map(a=>[a.resource_id,fmt(a.capacity_patients),a.reasons.map(fmt).join(', ')])}/>
      {transport.blocked.length>0&&<p className="h3-note">{transport.blocked.map(fmt).join(', ')}</p>}
    </>:<p className="h3-note">No eligible route; fleet comparison not performed.</p>}</>}
    <h3>Transport reservation</h3>
    {plan?<Table headers={['Plan','Ambulance','Capacity','Valid until']} rows={[[`${plan.plan_id} / v${plan.plan_version}`,plan.reservation.resource_id,plan.reservation.capacity_patients,plan.valid_until]]}/>:<p className="h3-note">No confirmed transport plan.</p>}
    <details><summary>Inspect calculated JSON</summary><pre className="json">{JSON.stringify(result,null,2)}</pre></details>
  </div>;
}

export default function H4Lab({request}) {
  const [scenario,setScenario] = useState('custom'), [config,setConfig] = useState(initial);
  const [result,setResult] = useState(null), [benchmark,setBenchmark] = useState(null);
  const [busy,setBusy] = useState(false), [benchBusy,setBenchBusy] = useState(false);
  const [error,setError] = useState(''), [benchError,setBenchError] = useState('');
  const disabled = busy || benchBusy;
  function clear(){setResult(null);setError('');}
  function change(next){setConfig(next);clear();}
  async function run(e){
    e.preventDefault();setBusy(true);clear();
    try {
      const custom = scenario==='custom';
      const data = custom?await request('h4/custom','POST',undefined,config):await request('h4/demo/'+scenario);
      if(data.simulated!==true || data.external_sending!==false || data.scenario!==scenario ||
        !(custom?['proposed','hold']:['planned','hold']).includes(data.state) ||
        !Array.isArray(data.route_comparison?.decisions) || !Array.isArray(data.route_comparison?.excluded) ||
        (custom?data.reservation_confirmed!==false:!Array.isArray(data.route_set?.failures)) ||
        (data.state==='planned'&&!data.transport_result?.plan?.reservation)) throw new Error('Unexpected H4 response');
      setResult(data);
    } catch(err){setError(err.message+' — check inputs and the updated shared backend. No fallback decision is shown.');}
    finally{setBusy(false);}
  }
  async function runBenchmark(){
    setBenchBusy(true);setBenchmark(null);setBenchError('');
    try{
      const data=await request('h4/benchmark');
      if(data.simulated!==true || data.external_sending!==false || !Array.isArray(data.rows) || !(data.total_runs>0)) throw new Error('Invalid benchmark response');
      setBenchmark(data);
    }catch(err){setBenchError(err.message);}finally{setBenchBusy(false);}
  }
  return <section className="panel">
    <header className="panel-head"><div><h2>H4 · Ambulance planning</h2><p>Goal-based decisions · Python backend · Synthetic evidence</p></div><span className="tag teal">Local simulation</span></header>
    <div className="h3-intro"><div><strong>Eligibility first. Multi-criteria ranking second.</strong><p>Enter your own synthetic evidence or replay an example. No real dispatch or end-to-end workflow execution.</p></div></div>
    <form onSubmit={run}><div className="h3-controls"><label>Scenario<select value={scenario} disabled={disabled} onChange={e=>{setScenario(e.target.value);clear();}}>{scenarios.map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label></div>
      {scenario==='custom'&&<CustomEditor config={config} change={change} busy={disabled}/>}
      <div className="h3-controls"><button type="submit" className="primary" disabled={disabled}>{busy?'Computing…':'Run H4 Agent'}</button><button type="button" className="secondary" disabled={disabled} onClick={runBenchmark}>{benchBusy?'Measuring…':'Run Benchmark'}</button></div>
    </form>
    {error&&<p role="alert" className="h3-error">{error}</p>}{benchError&&<p role="alert" className="h3-error">{benchError}</p>}
    {benchmark&&<Benchmark data={benchmark}/>}{result&&<Results result={result}/>}
    {!result&&!error&&<p className="h3-note">Run H4 to calculate a decision from the selected inputs.</p>}
  </section>;
}
