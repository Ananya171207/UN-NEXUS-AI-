import Briefing from './Briefing';
import { lazy, Suspense, useState } from 'react';
import { ArrowUpRight, Database, Globe, ListChecks, MapPinned, X } from 'lucide-react';
import Panel from '../../components/common/Panel';
import MetricCard from '../../components/common/MetricCard';
import DataBadge from '../../components/common/DataBadge';
import EmptyState from '../../components/common/EmptyState';


import useNow from '../../hooks/useNow';
import { NAV_ITEMS } from '../../data/navigation';
import { checkHealth, getDirectory, apiGet } from '../../services/api';
import saved from '../../data/savedNews.json';
import { getEvents } from '../../services/situationService';
import useAsync from '../../hooks/useAsync';
import { WORLD_VIEW, SEVERITY_LEVELS } from '../../data/taxonomy';
import './Overview.css';

const WorldMap = lazy(() => import('../../components/maps/WorldMap'));
const TrendChart = lazy(() => import('../../components/charts/TrendChart'));
const trends = () => apiGet('/api/indicators/coverage');
const trendKeys = ['life_expectancy', 'internet_use', 'renewable_electricity', 'school_enrollment'];

function greeting(date) {
  const h = date.getHours();
  if (h < 12) return 'Good morning';
  if (h < 18) return 'Good afternoon';
  return 'Good evening';
}

export default function Overview({ onNavigate }) {
  const [selectedId, setSelectedId] = useState(null);
  const [seriesId, setSeriesId] = useState('life_expectancy');
  const now = useNow(1000);
  const health = useAsync(checkHealth);
  const directory = useAsync(getDirectory);
  const feed = useAsync(getEvents);
  const indicators = useAsync(trends);
  const trendSeries = (indicators.data?.series || []).filter(s => trendKeys.includes(s.key) && Object.keys(s.world).length);
  const series = trendSeries.find(s => s.key === seriesId) || trendSeries[0];
  const countries = new Map((directory.data?.length ? directory.data : saved.countries).map(c => [c.id, c]));
  const events = (feed.data?.length ? feed.data : saved.events).map(e => ({
    ...e, location: e.location?.city || e.countryName || 'Global',
    region: e.region || e.source,
    position: Number.isFinite(e.latitude) && Number.isFinite(e.longitude) ?
      [e.latitude, e.longitude] : countries.get(e.countryId)?.position,
  }));
  const selected = events.find((e) => e.id === selectedId);
  const modules = NAV_ITEMS.filter((item) => item.id !== 'overview');

  const markers = events.slice(0, 12).map((e) => ({
    id: e.id,
    position: e.position,
    severity: e.severity,
    tooltip: `${e.location} · ${e.severity}`,
  }));
  const view = selected?.position ? { center: selected.position, zoom: 4 } : WORLD_VIEW;

  return (
    <div className="page overview">
      <header className="page-header reveal">
        <div>
          <div className="eyebrow">
            <span className="live-dot" /> {greeting(now)} · Global monitoring platform · v1.4
          </div>
          <h1>Global Intelligence Overview</h1>
          <p>Development, sustainability and international affairs in one workspace.</p>
        </div>
        <div className="header-meta">
          <div className="clock">
            <strong>{now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</strong>
            <small>{now.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</small>
          </div>
          <DataBadge type="reference">{feed.loading ? 'Updating feed' : events[0]?.source === 'Saved UN News' ? 'Saved articles' : events.length ? 'News feed' : 'No recent articles'}</DataBadge>
        </div>
      </header>

      <Briefing />

      {/* Facts about the framework are stable and well known, so they are tagged as reference. */}
      <section className="metrics-grid" aria-label="Key figures">
        <MetricCard index={1} label="UN member states" value={193} note="Scope of the platform" icon={Globe} badge="reference" />
        <MetricCard index={2} label="Sustainable Development Goals" value={17} note="2030 Agenda" icon={ListChecks} badge="reference" />
        <MetricCard index={3} label="SDG targets" value={169} note="Official framework" icon={MapPinned} badge="reference" />
        <MetricCard index={4} label="Data connection" value={health.loading ? 'Checking' : health.data ? 'Online' : 'Offline'} note={health.data ? 'UN NEXUS API' : 'Checking local server'} icon={Database} />
      </section>

      <section className="overview-grid">
        <Panel
          index={5}
          title="Global Situation Room"
          subtitle="Select a location or article. Pins show cities or country centres."
          actions={<button type="button" className="btn" onClick={() => onNavigate('situation-room')}>Explore map</button>}
          flush
          className="map-panel"
        >
          <div className="map-frame">
            <Suspense fallback={<p>Opening map…</p>}><WorldMap markers={markers} view={view} selectedId={selectedId} onSelect={setSelectedId} /></Suspense>
          </div>
          <div className="map-legend" aria-label="Severity legend">
            {SEVERITY_LEVELS.map((level) => (
              <span key={level} className={`severity severity-${level}`}>{level}</span>
            ))}
          </div>
        </Panel>

        <Panel
          index={6}
          title="Event feed"
          subtitle={events[0]?.source === 'Saved UN News'
            ? 'Saved UN News through ' + events[0].occurredAt.slice(0, 10) + (feed.loading ? ' · Checking live feeds…' : ' · Live feeds unavailable')
            : [...new Set(events.map(e => e.source))].join(' + ') || 'News sources'}
          actions={
            selected && (
              <button type="button" className="btn btn-ghost" onClick={() => setSelectedId(null)}>
                <X size={14} /> Clear
              </button>
            )
          }
          flush
          className="feed-panel"
        >
          {events.length === 0 ? (
            <EmptyState icon={Globe} title={feed.loading ? 'Loading news…' : 'No articles available'}>
              {feed.loading ? 'Checking UN News and GDELT.' : <button className="btn" onClick={feed.reload}>Retry news feed</button>}</EmptyState>
          ) : (
            <ul className="event-list">
              {events.slice(0, 12).map((event, i) => (
                <li key={event.id} className="reveal-left" style={{ '--i': i + 7 }}>
                  <button
                    type="button"
                    className={`event-item ${event.id === selectedId ? 'selected' : ''}`}
                    onClick={() => setSelectedId(event.id === selectedId ? null : event.id)}
                    aria-pressed={event.id === selectedId}
                  >
                    <div className="event-top">
                      <span className={`severity severity-${event.severity}`}>{event.severity}</span>
                      <span className="event-category">{event.category}</span>
                    </div>
                    <strong>{event.title}</strong>
                    <small>{event.location} · {event.region}</small>
                    {event.id === selectedId && <p>{event.summary}</p>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </section>

      <section className="overview-grid lower">
        <Panel index={8} title="World development trend"
          subtitle={series?.name || series?.title || "World Bank Open Data"}
          actions={series && <select className="select" value={series.key} style={{maxWidth: 190}}
                onChange={e => setSeriesId(e.target.value)} aria-label="Choose indicator">
                {trendSeries.map(t => <option key={t.key} value={t.key}>{t.title}</option>)}
              </select>}>
          {series ? <>
            <Suspense fallback={<p>Loading chart…</p>}><TrendChart key={series.key} data={Object.entries(series.world).map(([year,v]) => ({year,value: +v.toFixed(2)}))} unit={series.key === 'life_expectancy' ? 'years' : '%'} /></Suspense>
            <p className="chart-note"><a href={`https://data.worldbank.org/indicator/${series.code}`} target="_blank" rel="noreferrer">World Bank Open Data ↗</a> · World aggregate · Saved {series.fetched.slice(0,10)}</p>
          </> : <p className="chart-note">{indicators.loading ? 'Loading data…' : 'No saved time series available.'}</p>}
        </Panel>

        <Panel index={9} title="Platform modules" subtitle="Open a workspace" flush>
          <ul className="module-list">
            {modules.map((item, i) => {
              const Icon = item.icon;
              return (
                <li key={item.id} className="reveal-left" style={{ '--i': i + 10 }}>
                  <button type="button" className="module-item" onClick={() => onNavigate(item.id)}>
                    <Icon size={16} />
                    <span>
                      <strong>{item.label}</strong>
                      <small>{item.description}</small>
                    </span>
                    <span className="badge badge-neutral">
                      {item.status === 'available' ? 'Available' : 'In development'}
                    </span>
                    <ArrowUpRight size={14} />
                  </button>
                </li>
              );
            })}
          </ul>
        </Panel>
      </section>

      <footer className="page-footer">
        UN NEXUS AI · Reporting years vary by indicator. See Settings for service status.
      </footer>
    </div>
  );
}
