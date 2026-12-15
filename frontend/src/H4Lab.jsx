import React, {useState} from 'react';

const scenarios = [
  ['normal', 'Normal — valid route and mock reservation'],
  ['stale_road', 'Road version changed — block stale route'],
  ['insufficient_capacity', 'Insufficient ambulance capacity'],
];
const fmt = value => String(value ?? '—').replaceAll('_', ' ');
const minutes = seconds => seconds == null ? '—' : `${(seconds / 60).toFixed(1)} min`;

function Table({headers, rows}) {
  return <div className="table-wrap"><table>
    <thead><tr>{headers.map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
  </table>{!rows.length && <div className="empty">No matching records.</div>}</div>;
}

export default function H4Lab({request}) {
  const [scenario, setScenario] = useState('normal');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function run(event) {
    event.preventDefault();
    setBusy(true); setError(''); setResult(null);
    try {
      const data = await request('h4/demo/' + scenario);
      if (data.simulated !== true || data.external_sending !== false ||
          data.scenario !== scenario || !['planned', 'hold'].includes(data.state) ||
          !Array.isArray(data.route_comparison?.decisions) ||
          !Array.isArray(data.route_comparison?.excluded) ||
          !Array.isArray(data.route_set?.failures) ||
          (data.state === 'planned' && !data.transport_result?.plan?.reservation)) {
        throw new Error('Unexpected H4 response');
      }
      setResult(data);
    } catch (err) {
      setError(err.message + ' — check the shared backend. No fallback decision is shown.');
    } finally { setBusy(false); }
  }

  const [benchmark, setBenchmark] = useState(null);
  const [benchBusy, setBenchBusy] = useState(false);
  const [benchError, setBenchError] = useState('');

  async function runBenchmark() {
    setBenchBusy(true);
    setBenchmark(null);
    setBenchError('');
    try {
      const data = await request('h4/benchmark');
      if (data.simulated !== true ||
          data.external_sending !== false ||
          !Array.isArray(data.rows)) {
        throw new Error('Invalid benchmark response');
      }
      setBenchmark(data);
    } catch (err) {
      setBenchError(err.message);
    } finally {
      setBenchBusy(false);
    }
  }

  const plan = result?.transport_result?.plan;
  const comparison = result?.route_comparison;
  return <section className="panel">
    <header className="panel-head"><div>
      <h2>H4 · Ambulance planning</h2>
      <p>Goal-based decisions · Python backend · Synthetic evidence</p>
    </div><span className="tag teal">Local simulation</span></header>
    <div className="h3-intro"><div><strong>Validity first. Lowest ETA second.</strong>
      <p>Check route freshness and capacity, then verify the recorded C4 reservation. No real dispatch or end-to-end workflow execution.</p>
    </div></div>
    <form onSubmit={run}><div className="h3-controls">
      <label>Scenario<select value={scenario} disabled={busy || benchBusy} onChange={e => {
        setScenario(e.target.value); setResult(null); setError('');
      }}>{scenarios.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <button type="submit" className="primary" disabled={busy || benchBusy}>{busy ? 'Computing…' : 'Run H4 Agent'}</button>
          <button type="button" className="secondary"
        disabled={busy || benchBusy} onClick={runBenchmark}>
        {benchBusy ? 'Measuring...' : 'Run Benchmark'}
      </button>
    </div></form>

    {benchError && <p className="h3-error">{benchError}</p>}
    {benchmark && <section className="h3-chart">
      <h3>H4 Performance Benchmark</h3>
      <div className="hub-foundation-grid">
        <div><small>Executions</small><strong>{benchmark.total_runs}</strong></div>
        <div><small>Correct decisions</small><strong>{benchmark.correct}/{benchmark.total_runs}</strong></div>
        <div><small>Success rate</small><strong>{(100 * benchmark.correct / benchmark.total_runs).toFixed(1)}%</strong></div>
      </div>
      <Table headers={['Scenario', 'Mean (ms)', 'Median (ms)', 'Min (ms)', 'Max (ms)', 'Correct']}
        rows={benchmark.rows.map(r => [
          fmt(r.scenario), r.mean_ms.toFixed(3),
          r.median_ms.toFixed(3), r.min_ms.toFixed(3),
          r.max_ms.toFixed(3), `${r.correct}/${r.runs}`
        ])}/>
      <p className="h3-note">Local synthetic benchmark. Not end-to-end or clinical validation.</p>
    </section>}
    {error && <p role="alert" className="h3-error">{error}</p>}
    {!result && !error && <p className="h3-note">Run a scenario to calculate the H4 decision using the shared mock data.</p>}
    {result && <div className="h3-results" aria-live="polite">
      <div className="hub-foundation-grid">
        <div><small>Transport decision</small><strong>{result.state.toUpperCase()}</strong></div>
        <div><small>Patients</small><strong>{result.patient_count}</strong></div>
        <div><small>Road version</small><strong>{result.road_state_version}</strong></div>
        <div><small>Route ETA</small><strong>{minutes(plan?.route?.eta_s)}</strong></div>
      </div>
      <p className="h3-note">{result.reason_code ? `Reason: ${fmt(result.reason_code)}` : 'Mock reservation validated. Not dispatch approval.'}</p>
      <h3>Route decisions</h3>
      <Table headers={['Facility', 'Route', 'ETA', 'Decision']} rows={comparison.decisions.flatMap(d =>
        d.alternatives.length ? d.alternatives.map(r => [d.facility_id, r.route_id, minutes(r.eta_s),
          r.route_id === d.selected_route_id ? 'Selected · lowest valid ETA' : 'Alternative']) :
          [[d.facility_id, '—', '—', d.reason]])}/>
      <h3>Excluded routes</h3>
      <Table headers={['Facility', 'Route', 'Reason']} rows={[
        ...comparison.excluded.map(r => [r.facility_id, r.route_id, r.reasons.map(fmt).join(', ')]),
        ...result.route_set.failures.map(r => [r.facility_id, '—', fmt(r.reason_code)]),
      ]}/>
      <h3>Transport reservation</h3>
      {plan ? <Table headers={['Plan', 'Ambulance', 'Capacity', 'Valid until']} rows={[[
        `${plan.plan_id} / v${plan.plan_version}`, plan.reservation.resource_id,
        plan.reservation.capacity_patients, plan.valid_until,
      ]]}/> : <p className="h3-note">No confirmed transport plan.</p>}
      <details><summary>Inspect calculated JSON</summary><pre className="json">{JSON.stringify(result, null, 2)}</pre></details>
    </div>}
  </section>;
}
