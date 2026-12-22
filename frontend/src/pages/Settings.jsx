import Panel from '../components/common/Panel';
import useAsync from '../hooks/useAsync';
import { apiGet, API_BASE_URL, getFeedStatus } from '../services/api';
import { getResearchStatus } from '../services/researchService';

const getCoverage = () => apiGet('/api/indicators/coverage');
export default function Settings() {
  const dataset = useAsync(getCoverage);
  const series = dataset.data?.series || [];
  const research = useAsync(getResearchStatus);
  const feeds = useAsync(getFeedStatus);
  const report = research.data;
  return <div className="page">
    <header className="page-header">
      <div><div className="eyebrow">Settings</div><h1>Connections</h1><p>Check service configuration and the last news refresh.</p></div>
      <button className="btn" onClick={() => {research.reload(); feeds.reload(); dataset.reload();}}>Check again</button>
    </header>
    <Panel title="Research Assistant" subtitle={API_BASE_URL} className="mb">
      {research.error ? <p>{research.error.message}</p> : !report ? <p>Checking service…</p> : <>
        <p className="signal-caption">Local replies available · {report.ready ? 'Web research configured' : 'Web research needs setup'}</p>
        <div className="feed-state"><strong>{report.ai.provider} · {report.ai.model}</strong><span>{report.ai.configured ? 'Configured' : 'Missing AI configuration'}</span></div>
        <div className="feed-state"><strong>{report.search.provider} search</strong><span>{report.search.configured ? 'Configured' : 'Missing search key'}</span></div>
        {report.problems.length > 0 && <p className="signal-caption">{report.problems.join('. ')}. Add the missing settings to <code>backend/.env</code> and restart UN NEXUS.</p>}
        <p className="fine-print">A configured service has the required settings. A successful query confirms access.</p>
      </>}
    </Panel>
    <Panel title="World Bank Open Data" className="mb" subtitle="Saved observations help the dashboard load when the network is slow.">
      <p className="signal-caption">{series.length ? `${series.length} indicator series in the local cache. Dates below show when the app retrieved each series.` : 'No indicator snapshot loaded.'}</p>
      <details><summary>Indicator sources and dates</summary>
        {series.map(s => <div key={s.key} className="feed-state"><a href={`https://data.worldbank.org/indicator/${s.code}`} target="_blank" rel="noreferrer">{s.title} ↗</a><span>{s.fetched.slice(0,10)}</span></div>)}
      </details>
    </Panel>
    <Panel title="News feeds" subtitle="Open the Situation Room to request articles.">
      {feeds.error && <p>{feeds.error.message}</p>}
      {feeds.data?.map(feed => <div className="feed-state" key={feed.source}>
        <strong>{feed.source}</strong><span>{feed.status.replaceAll('_', ' ')} · {feed.articleCount} articles</span>
        <span>{feed.status === 'saved' ? 'Offline copy' : feed.lastSuccess ? new Date(feed.lastSuccess).toLocaleString() : 'No successful fetch yet'}</span>
      </div>)}
    </Panel>
  </div>;
}
