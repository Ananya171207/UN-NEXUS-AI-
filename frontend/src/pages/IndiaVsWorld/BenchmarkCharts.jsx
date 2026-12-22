import { formatValue } from './utils';

function gapLabel(indicator, gap) {
  const sign = gap < 0 ? '−' : gap > 0 ? '+' : '';
  const amount = Math.abs(gap);
  if (amount === 0) return 'Equal';
  if (indicator.format.kind === 'percent') return sign + Number(amount.toPrecision(3)) + ' pp';
  const label = formatValue(indicator, amount);
  return sign + (label === formatValue(indicator, 0) ? '< ' + 10 ** -indicator.format.decimals + ' ' + indicator.unit : label);
}

function Range({ row, meta }) {
  const lo = Math.min(row.low, row.india);
  const hi = Math.max(row.high, row.india);
  const pos = n => (hi === lo ? 50 : 100 * (n - lo) / (hi - lo)) + '%';
  const years = [...new Set(row.peerYears.map(y => y || 'unknown'))].sort().join(', ');
  const mark = n => formatValue(meta, n);
  return <div className="bench-range">
    <div><strong>{row.label}</strong><small>{row.stale && 'Cached · '}{row.peers.join(' · ')}</small></div>
    <div className="bench-track" aria-hidden="true">
      <i style={{ left:pos(row.low), right:'calc(100% - ' + pos(row.high) + ')' }}/>
      <b style={{ left:pos(row.peerMedian) }}/>
      <em style={{ left:pos(row.india) }}/>
    </div>
    <div className="bench-values">
      <span>India <b>{mark(row.india)}</b> · {row.indiaYear || 'unknown'}</span>
      <span>Peer median <b>{mark(row.peerMedian)}</b> · {years}</span>
    </div>
    <small>Peer range {mark(row.low)} – {mark(row.high)}</small>
  </div>;
}

export default function BenchmarkCharts({ comparison, indicator, analytics, stats }) {
  const peers = analytics.values.filter(r => r.usable && r.country !== 'IND')
    .map(r => ({...r, gap:r.value - analytics.baseline.value})).sort((a,b) => b.gap - a.gap);
  const scale = Math.max(...peers.map(r => Math.abs(r.gap))) || 1;
  const name = code => comparison.countryMetadata[code].name;
  const details = stats?.context || [];
  return <div className="bench">
    {stats && <div className="bench-kpis">
      <div><small>India</small><strong>{formatValue(indicator,analytics.baseline.value)}</strong></div>
      <div><small>Peer median</small><strong>{formatValue(indicator,stats.peerMedian)}</strong></div>
      <div><small>Closest to India</small><strong>{stats.closest.map(name).join(', ')}</strong></div>
    </div>}
    <section className="bench-card" aria-label="Difference from India">
      <h4>Difference from India</h4>
      <small>{indicator.label} · {indicator.format.kind === 'percent' ? 'percentage points (pp)' : indicator.unit}</small>
      <div className="bench-axis"><span>Lower</span><span>India</span><span>Higher</span></div>
      {peers.map(r => <div className="bench-row" key={r.country}>
        <span>{name(r.country)}</span>
        <div aria-hidden="true"><i className={r.gap < 0 ? 'left' : ''} style={{ width:Math.abs(r.gap) * 50 / scale + '%' }}/></div>
        <strong>{gapLabel(indicator,r.gap)}</strong>
      </div>)}
    </section>
    {details.length > 0 && <section className="bench-card" aria-label="Related indicators">
      <h4>Beyond {indicator.label}</h4>
      <div className="bench-legend"><span>India</span><span>Peer median</span><span>Peer range</span></div>
      {details.map(r => <Range row={r} key={r.key} meta={comparison.indicatorMetadata.find(m => m.key === r.key)}/>)}
      <small>Each line uses its own scale. Medians exclude India and missing values. The selected peers may report in different years.</small>
    </section>}
  </div>;
}
