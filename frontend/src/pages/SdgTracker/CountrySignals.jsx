import { useCallback, useState } from 'react';
import Panel from '../../components/common/Panel';
import useAsync from '../../hooks/useAsync';
import { apiGet, getDirectory } from '../../services/api';
import { sdgs } from '../../data/sdg';

import GoalEvidence from './GoalEvidence';

const getMeasures = options => apiGet('/api/sdg/catalogue',options);

export default function CountrySignals() {
  const [code, setCode] = useState('IND');
  const [selected, setSelected] = useState(3);
  const [query, setQuery] = useState('');
  const catalogue = useAsync(getMeasures);
  const [revision, refreshDetail] = useState(0);
  const directory = useAsync(getDirectory);
  const load = useCallback(() => apiGet(`/api/countries/${code}/sdg-signals`), [code]);
  const {data, loading, error, reload} = useAsync(load);
  const country = directory.data?.find(c => c.code === code);
  const goals = data?.countryCode === code ? data.goals : [];
  const goal = sdgs.find(g => g.number === selected);
  const selectedData = goals.find(g => g.sdg === selected);
  const q = query.trim().toLowerCase();
  const visible = sdgs.filter(g => !q || String(g.number) === q || (g.name + ' ' + g.description).toLowerCase().includes(q));

  return <>
    <div className="panel sdgt-filters">
      <label className="section-label" htmlFor="sdg-country">Country</label>
      <select id="sdg-country" className="select" value={code} onChange={e => setCode(e.target.value)}>
        {(directory.data || [{code: 'IND', name:'India'}]).map(c =>
          <option value={c.code} key={c.code}>{c.name}</option>)}
      </select>
      <input type="search" className="select" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search all 17 goals" aria-label="Search goals" />
      <button className="btn" onClick={() => {directory.reload(); reload(); catalogue.reload(); refreshDetail(n => n+1);}} disabled={loading}>Refresh</button>
    </div>
    <div role="status" className="feed-state">
      {directory.error ? 'Country list unavailable. Try refreshing.' :
        'Choose a goal to see reported values, trends and an AI explanation. Reporting years vary by measure.'}
    </div>
    <div className="sdgt-main">
      <div className="sdgt-grid">
        {!visible.length && <p>No matching goals. <button className="btn" onClick={() => setQuery('')}>Reset</button></p>}
        {visible.map(g => {
          const measures = catalogue.data?.[g.number];
          return <button key={g.number} type="button" className={`sdgt-card ${g.number === selected ? 'selected' : ''}`}
            style={{'--goal':g.color}} aria-pressed={selected === g.number} onClick={() => {
              setSelected(g.number);
              if (window.matchMedia('(max-width:1100px)').matches) requestAnimationFrame(() => document.querySelector('.sdgt-detail-panel')?.scrollIntoView({block:'start'}));
            }}>
            <span className="sdgt-num">{g.number}</span>
            <span className="sdgt-card-body"><strong>{g.name}</strong>
              <small className="signal-line">{measures ? measures.length + (measures.length === 1 ? ' measure' : ' measures') : 'View indicators'}</small>
            </span>
          </button>;
        })}
      </div>
      <Panel key={code + selected + "-" + revision} title={`Goal ${goal.number} · ${goal.name}`} subtitle={country?.name || code} className="sdgt-detail-panel">
        <p className="signal-caption">{goal.description}</p>
        <GoalEvidence code={code} alpha2={country?.id} goal={selected}/>
        {selectedData && <details className="goal-more"><summary>Additional World Bank context</summary>
        {loading ? <p role="status">Loading observations…</p> : error ? <p>World Bank observations could not be loaded. Refresh to try again.</p> :
          !selectedData ? <p>This goal has no indicator in the current dataset.</p> :
          selectedData.signals.map(s => <section key={s.indicatorKey} className="signal-row">
            <strong>{s.indicatorName}</strong>
            <div className="signal-figure">{s.availability === 'available' && Number.isFinite(s.value) ?
              <>{s.value.toLocaleString('en-US', {maximumSignificantDigits: 6})} <small>{s.unit} · {s.year}</small></> :
              <small>{s.availability === 'pending' ? 'Still loading. Refresh shortly.' : 'No value available'}</small>}</div>
            <p>{s.explanation}</p>
            <small>{s.sdgIndicator ? 'SDG indicator ' + s.sdgIndicator : 'Related measure'}{s.stale && ' · Saved data'}{s.outdated && ' · Older observation'}</small>
            {s.indicatorCode && <a href={`https://data.worldbank.org/indicator/${encodeURIComponent(s.indicatorCode)}?locations=${country?.id || ''}`} target="_blank" rel="noreferrer">World Bank · {s.indicatorCode} ↗</a>}
          </section>)}
        </details>}
        <p className="fine-print">Trends compare the last two reported values. Individual measures cannot establish an overall goal score.</p>
      </Panel>
    </div>
  </>;
}
