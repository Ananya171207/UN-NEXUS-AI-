import BenchmarkCharts from './BenchmarkCharts';
import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Sparkles } from 'lucide-react';
import { apiGet } from '../../services/api';
import { formatValue } from './utils';
import './ComparisonInsight.css';

const messages = {
  disabled: 'Add DASHBOARD_GROQ_API_KEY to backend/.env and restart to enable AI.',
  limited: 'The dashboard reached a request limit. Try again later.',
  unavailable: 'AI analysis is unavailable right now. The World Bank comparison is still available.',
  credentials: 'Groq rejected the dashboard key. Check DASHBOARD_GROQ_API_KEY and restart.',
  model: 'Groq could not process this request. Check the dashboard model setting.',
  insufficient: 'Select an indicator with observations for India and at least one other country.',
  rejected: 'The AI response failed validation. You can still compare the figures below.',
  changed: 'The observations changed while the chart was open. Refresh the comparison before analysing it.',
};

export default function ComparisonInsight({ comparison, indicator, analytics, refresh }) {
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const pending = useRef(null);
  useEffect(() => () => pending.current?.abort(), []);
  const rows = analytics.values.filter(row => row.usable);
  const available = analytics.baseline.available && analytics.comparable;
  const locations = rows.map(r => comparison.countryMetadata[r.country].alpha2).join('-');
  const link = 'https://data.worldbank.org/indicator/' + encodeURIComponent(indicator.worldBankCode)
    + '?locations=' + encodeURIComponent(locations);

  async function analyse() {
    if (pending.current || !available) return;
    const controller = new AbortController();
    pending.current = controller;
    const deadline = setTimeout(() => controller.abort(), 55000);
    setLoading(true);
    setResult(null);
    try {
      const params = new URLSearchParams({ countries: comparison.countries.join(','), indicator: indicator.key, expanded: 'true' });
      const data = await apiGet('/api/compare/insights?' + params, { signal: controller.signal });
      const matches = data.indicator === indicator.key && data.countries.join() === comparison.countries.join()
        && data.observations.length === rows.length && rows.every(row => data.observations.some(
          v => v.country === row.country && v.value === row.value && v.year === row.year && v.stale === row.stale
        ));
      setResult(matches ? data : { status: 'changed' });
    } catch {
      setResult({ status: 'unavailable' });
    } finally {
      clearTimeout(deadline);
      pending.current = null;
      setLoading(false);
    }
  }

  const ai = result?.analysis;
  return (
    <section className="iw-analysis" aria-label="AI comparison">
      <div className="iw-analysis-top">
        <div>
          <h3><Sparkles size={16} aria-hidden="true"/> AI comparison</h3>
          <small>{indicator.label} · {rows.length} of {comparison.countries.length} countries with data</small>
        </div>
        {result?.status === 'changed' ?
          <button type="button" className="btn" onClick={refresh}>Refresh comparison</button> :
          <button type="button" className="btn" disabled={loading || !available}
            onClick={() => ai ? setResult(null) : analyse()}>
            {loading ? 'Analysing…' : ai ? 'Hide analysis' : result ? 'Try again' : 'Analyse with AI'}
          </button>}
      </div>
      <div aria-live="polite">
        {!available && <p>{messages.insufficient}</p>}
        {result && !ai && <p>{messages[result.status] || messages.unavailable}</p>}
        {(result || loading) && available && result?.status !== 'changed' && <>
          {loading && <p role="status">Reading the comparison and related indicators…</p>}
          {ai && <div className="iw-reading"><strong>How India compares</strong><p>{ai.interpretation}</p></div>}
          <BenchmarkCharts comparison={comparison} analytics={analytics} indicator={indicator} stats={result?.benchmarks} />
          <div className="iw-evidence">
            {rows.map(r => <span key={r.country}>
              <b>{comparison.countryMetadata[r.country].name}</b> {formatValue(indicator, r.value)} · {r.year || 'Year unknown'}{r.stale && ' · Cached'}
            </span>)}
          </div>
          {analytics.yearsDiffer && <p className="iw-year-note">Reporting years differ. Treat the gaps as approximate.</p>}
          {ai && <>
            <div className="iw-reading"><strong>What to keep in mind</strong><p>{ai.caution}</p></div>
            <div className="iw-reading"><strong>Policy idea to explore</strong><p>{ai.policy}</p></div>
            <small>Groq AI{result.status === 'cached' && ' · Cached'} · Check the figures before using this interpretation.</small>
          </>}
          <a href={link} target="_blank" rel="noopener noreferrer">World Bank · {indicator.worldBankCode} <ArrowUpRight size={13}/></a>
        </>}
      </div>
    </section>
  );
}
