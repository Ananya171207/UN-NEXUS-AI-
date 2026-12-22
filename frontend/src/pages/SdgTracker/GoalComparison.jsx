import { useState } from 'react';
import './GoalComparison.css';

const number = n => n.toLocaleString('en-US', {maximumSignificantDigits:4});
const percent = row => row.unit.includes('%');
const amount = (row,n) => number(n) + (percent(row) ? '%' : '');
function signed(row,n) {
  return (n > 0 ? '+' : n < 0 ? '−' : '') + number(Math.abs(n)) + (percent(row) ? ' pp' : '');
}

function PeerGaps({country,row}) {
  const {peers,median,closest,aligned} = row.benchmark;
  const scale = Math.max(...peers.map(p => Math.abs(p.gap))) || 1;
  return <>
    <div className="goal-kpis">
      <div><small>{country} · {row.year}</small><b>{amount(row,row.value)}</b></div>
      <div><small>Peer median</small><b>{aligned ? amount(row,median) : 'Mixed years'}</b></div>
      <div><small>Closest value</small><b>{closest.join(' / ')}</b></div>
    </div>
    <div className="goal-plot" role="group" aria-label="Peer differences">
      <h4>Difference from {country}</h4>
      <small>{percent(row) ? 'Percentage points (pp)' : row.unit} · {aligned ? row.year : 'Years differ. Gaps are approximate.'}</small>
      <div className="goal-gap goal-axis"><span>Lower</span><span>0</span><span>Higher</span></div>
      {[...peers].sort((a,b) => b.gap-a.gap).map(p => <div className="goal-gap" key={p.country}>
        <span>{p.name}{!aligned && ' · ' + p.year}</span>
        <div aria-hidden="true"><i className={p.gap<0?'neg':''} style={{width:50*Math.abs(p.gap)/scale+'%'}}/></div>
        <b>{signed(row,p.gap)}</b>
      </div>)}
      <details><summary>Saved peer values · {row.sourceCode}</summary>
        {peers.map(p => <div className="goal-peer" key={p.country}><span>{p.name} · {p.year}</span><b>{amount(row,p.value)}</b><small>Retrieved {p.retrieved}</small></div>)}
      </details>
    </div>
  </>;
}

function Ranges({rows,country}) {
  const comparable = rows.filter(r=>r.benchmark?.aligned);
  if (!comparable.length) return null;
  return <div className="goal-plot" role="group" aria-label="Indicator ranges">
    <h4>How the measures compare</h4>
    <div className="goal-key"><span>{country}</span><span>Median</span><span>Peer range</span></div>
    {comparable.map(r=>{
      const {median,peers} = r.benchmark;
      const vals = peers.map(p=>p.value);
      const low = Math.min(...vals), high = Math.max(...vals);
      const min = Math.min(low,r.value), max = Math.max(high,r.value);
      const pos = value => max===min ? 50 : (value-min)/(max-min)*100;
      return <div className="goal-range" key={r.key}>
        <strong>{r.name}</strong>
        <small>{r.year} · {r.unit} · {peers.map(p=>p.country).join(', ')}</small>
        <div className="goal-track" aria-hidden="true">
          <i style={{left:pos(low)+'%',width:pos(high)-pos(low)+'%'}}/>
          <b style={{left:pos(median)+'%'}}/><em style={{left:pos(r.value)+'%'}}/>
        </div>
        <div><span>{country} <b>{amount(r,r.value)}</b></span><span>Median <b>{amount(r,median)}</b></span></div>
        <small>{low===high?'Peer value':'Peer range'} {amount(r,low)}{low!==high && ' – '+amount(r,high)}</small>
      </div>;
    })}
    <small>Each line uses its own scale. Medians use saved values for the same year and exclude {country}.</small>
  </div>;
}

export default function GoalComparison({rows,country}) {
  const [focus,setFocus]=useState('');
  const measures=rows.filter(r=>r.benchmark);
  const row=measures.find(r=>r.key===focus) || measures.find(r=>r.benchmark.aligned) || measures[0] || rows[0];
  return <div className="goal-comparison">
    {measures.length>1 ? <label>Focus measure
      <select className="select" aria-label="Focus measure" value={row.key} onChange={e=>setFocus(e.target.value)}>
        {measures.map(r=><option key={r.key} value={r.key}>{r.name}</option>)}
      </select>
    </label> : <strong>{row.name}</strong>}
    <small>{row.unit} · {row.stale && 'Saved · '}{row.sourceCode}</small>
    {row.benchmark ? <PeerGaps row={row} country={country}/> : <p>Matching peer observations are unavailable. Showing {country}’s own data.</p>}
    {row.previous && <div className="goal-change">
      <strong>Change since {row.previous.year}</strong>
      <b>{signed(row,row.change)}{!percent(row) && ' '+row.unit}</b>
      <small>{amount(row,row.previous.value)} in {row.previous.year} → {amount(row,row.value)} in {row.year}</small>
    </div>}
    <Ranges rows={rows} country={country}/>
  </div>;
}
