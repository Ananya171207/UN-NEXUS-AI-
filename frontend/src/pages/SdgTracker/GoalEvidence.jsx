import GoalComparison from './GoalComparison';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { API_BASE_URL, apiGet } from '../../services/api';
import useAsync from '../../hooks/useAsync';

const fmt = n => n.toLocaleString('en-US',{ maximumSignificantDigits:5 });
const issues = {
  disabled: 'Add DASHBOARD_GROQ_API_KEY in backend/.env and restart for AI explanations.',
  changed: 'This view has expired. Refresh the indicators before trying again.',
  credentials:'Groq rejected the dashboard key. Check it and restart the server.',
  limited:'The dashboard reached its AI limit. Try again later.',
  rejected:'The explanation could not be verified. The observations are still available.',
};

function Explain({path, version, rows, country}) {
  const [result, setResult] = useState(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const pending = useRef(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function explain() {
    if (pending.current) return;
    if (open) { setOpen(false); return; }
    setOpen(true);
    if (result?.analysis) return;
    const controller = new AbortController();
    pending.current = controller;
    const timer = setTimeout(() => controller.abort(), 43000);
    setBusy(true);
    setResult(null);
    try {
      const request = async () => {
        const r = await fetch(API_BASE_URL + path + '/analysis?version=' + version, {method:'POST', signal:controller.signal});
        if (!r.ok) throw new Error();
        return r.json();
      };
      let data = await request();
      if (data.status === 'changed') {
        const latest = await apiGet(path, { signal:controller.signal });
        if (latest.version === version) data = await request();
      }
      setResult(data);
    } catch {
      setResult({status:'offline'});
    } finally {
      clearTimeout(timer);
      pending.current = null;
      setBusy(false);
    }
  }
  const ai = result?.analysis;
  return <section className="goal-ai" aria-label="Goal analysis">
    <button className="btn" aria-expanded={open} disabled={busy} onClick={explain}>
      <Sparkles size={15}/>{busy ? 'Analysing…' : open ? 'Hide analysis' : result?.analysis ? 'Show analysis' : 'Analyse goal with AI'}
    </button>
    {open && <>
      <div aria-live="polite">
        {busy && <p className="goal-state">The charts are ready. Groq is preparing the explanation…</p>}
        {ai ? <div className="goal-text">
          <strong>How {country} compares</strong><p>{ai.reading}</p>
          <small>Groq AI · {result.status === 'cached' && 'Cached · '}Check the figures below.</small>
        </div> : result && <p className="goal-state">{issues[result.status] || 'AI is unavailable.'} The charts use reported data.</p>}
      </div>
      <GoalComparison country={country} rows={rows}/>
      {ai && <div className="goal-text">
        <strong>What to keep in mind</strong><p>{ai.caution}</p>
        <strong>Policy idea to explore</strong><p>{ai.policy}</p>
        <strong>Research question</strong><p>{ai.question}</p>
      </div>}
    </>}
  </section>;
}

function History({row}) {
  const points = row.history;
  if (!points || points.length < 2) return null;
  const first = points[0], last = points.at(-1);
  const lo = Math.min(...points.map(o => o.value)), hi = Math.max(...points.map(o => o.value));
  const x = p => 6 + 288 * (p.year - first.year) / (last.year - first.year || 1);
  const y = p => hi === lo ? 34 : 60 - 52 * (p.value - lo) / (hi - lo);
  const coords = points.map(p => x(p) + ',' + y(p)).join(' ');
  return <div className="goal-series">
    <svg viewBox="0 0 300 68" role="img" aria-label={row.name + ' from ' + first.year + ' to ' + last.year}>
      <path d="M6 8H294 M6 34H294 M6 60H294" stroke="#e5e1ed" strokeDasharray="3 4"/>
      <polyline points={coords} fill="none" stroke="#735799" strokeWidth="2.4" strokeLinejoin="round"/>
      {points.map(pt => <circle key={pt.year} cx={x(pt)} cy={y(pt)} r={pt===last ? 4 : 1.8} fill="#735799"><title>{pt.year} · {fmt(pt.value)}</title></circle>)}
    </svg>
    <small><span>{first.year} · {fmt(first.value)}</span><span>{last.year} · {fmt(last.value)}</span></small>
    <details><summary>Reported values ({points.length})</summary>
      <table><thead><tr><th>Year</th><th>{row.unit}</th></tr></thead><tbody>
      {points.slice().reverse().map(o => <tr key={o.year}><td>{o.year}</td><td>{fmt(o.value)} {o.note}</td></tr>)}
      </tbody></table>
    </details>
  </div>;
}

function Measure({row,alpha2,goal}) {
  const un = row.source === 'UN SDG Global Database';
  const url = un ? 'https://unstats.un.org/sdgs/dataportal/database' :
    'https://data.worldbank.org/indicator/' + encodeURIComponent(row.sourceCode) + '?locations=' + (alpha2 || '');
  return <article className="signal-row goal-measure">
    <strong>{row.name}</strong>
    {row.status === 'available' ? <>
      <div className="signal-figure">{fmt(row.value)} <small>{row.unit} · {row.year}</small></div>
      {row.previous && <small className="goal-direction" data-trend={row.trend}>
        {row.trend || (row.change > 0 ? 'Increased' : row.change < 0 ? 'Decreased' : 'Unchanged')} from {fmt(row.previous.value)} in {row.previous.year}
      </small>}
      <History row={row}/>
      <p>{row.description}</p>
      <small>{row.match === 'context' ? 'Related measure' : (row.match === 'proxy' ? 'Proxy for ' : '') + 'SDG ' + row.officialCodes.filter(c => c.startsWith(goal+'.')).join(', ')}
        {row.stale && ' · Saved data'}{row.retrievedAt && ' · Retrieved ' + row.retrievedAt.slice(0,10)}</small>
      <a href={url} rel="noreferrer" target="_blank">{row.source} · {row.sourceCode} ↗</a>
      {row.note && <small>{row.note}</small>}
      {row.warnings.map(w => <small className="goal-note" key={w}>{w}</small>)}
    </> : <p>{row.status === 'pending' ? 'Still loading. Refresh shortly.' : row.status === 'no_data' ? 'No reported value.' : 'Source unavailable. Try refreshing.'}</p>}
  </article>;
}

export default function GoalEvidence({code,alpha2,goal}) {
  const path = '/api/countries/' + code + '/sdg/detail/' + goal;
  const load = useCallback(options => apiGet(path,options), [path]);
  const {data,loading,error,reload} = useAsync(load);
  if (loading) return <p role="status">Checking UN and World Bank observations…</p>;
  if (error) return <p>Unable to load this goal. <button className="btn" onClick={reload}>Try again</button></p>;
  return <>
    <div className="goal-count">{data.summary.byStatus.available || 0} of {data.summary.total} measures available</div>
    {data.version && <Explain country={data.country.name} rows={data.indicators.filter(r=>r.status==='available')} path={path} version={data.version} key={data.version}/>}
    {data.indicators.map(row => <Measure key={row.key} row={row} alpha2={alpha2} goal={goal}/>)}
  </>;
}
