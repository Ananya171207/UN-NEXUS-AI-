import { useEffect, useState } from 'react';
import { ArrowUpRight, BellRing, Compass, Earth, MapPin, RefreshCw, Sparkles, Target, Lightbulb } from 'lucide-react';
import { apiGet } from '../../services/api';
import './Briefing.css';

const sections = [
  ['global', 'Global briefing', Earth],
  ['alerts', 'Critical alerts', BellRing],
  ['sdg', 'SDG analysis', Target],
  ['india', 'India spotlight', MapPin],
  ['watch', 'What to watch', Compass],
  ['actions', 'Policy ideas', Lightbulb],
];
const messages = {
  disabled: 'To enable AI, set DASHBOARD_GROQ_API_KEY in backend/.env and restart the server.',
  credentials: 'Groq rejected the dashboard key. Check DASHBOARD_GROQ_API_KEY and restart.',
  model: 'Groq rejected the request. Check the dashboard model and your account access.',
  unavailable: 'Groq could not complete this briefing. You can still read the original articles.',
  limited: 'The dashboard has reached a request limit. Try again later.',
  empty: 'No articles are available for a briefing yet.',
  rejected: 'The response did not pass source checks. Read the articles below.',
};
const gaps = {
  india: 'No India-specific coverage was found in this selection.',
  alerts: 'No stories in this selection were flagged high or critical.',
  sdg: 'No direct SDG links were found in this selection.',
};
const formatDate = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric',
});

export default function Briefing() {
  const [active, setActive] = useState('global');
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ loading: true });
  const { data, loading, error } = state;
  useEffect(() => {
    let stopped = false, timer, deadline, controller;
    async function load() {
      if (stopped) return;
      controller = new AbortController();
      deadline = setTimeout(() => controller.abort(), 55000);
      setState(s => ({ ...s, loading: true, error: false }));
      let seconds = 1800;
      try {
        const result = await apiGet('/api/overview/briefing', { signal: controller.signal });
        if (!result?.sections?.global) throw new Error('No briefing');
        if (result.status === 'generated') seconds = Math.max(1, result.refreshSeconds || 1800);
        if (!stopped) setState({ data: result, loading: false });
      } catch {
        if (!stopped) setState(s => ({ ...s, loading: false, error: true }));
      } finally {
        clearTimeout(deadline);
        if (!stopped) timer = setTimeout(load, seconds * 1000);
      }
    }
    timer = setTimeout(load, 0);
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearTimeout(deadline);
      controller?.abort();
    };
  }, [attempt]);

  const current = data?.sections[active];
  const ai = Boolean(current?.text);
  const timestamp = data && new Date(data.createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const message = data && (messages[data.status] || (!current.sources.length ? gaps[active] : 'Read the source coverage for this topic.'));
  return (
    <section className="panel brief" aria-label="AI Global Intelligence Briefing">
      <header className="brief-head">
        <div className="brief-title">
          <span className="brief-mark"><Sparkles size={18} /></span>
          <div>
            <h2>Global Intelligence Briefing</h2>
            <div className="brief-meta">
              {data?.count > 0 ? <>
                <strong>{data.saved ? 'Saved news' : 'News feed'}</strong> · {data.count} {data.count === 1 ? 'article' : 'articles'}
                {data.asOf && ' through ' + formatDate(data.asOf)}
              </> : 'Situation Room coverage'}
            </div>
          </div>
        </div>
        <div className="brief-state">
          {data && <span className={ai ? 'brief-ai' : ''}>{ai ? 'Groq AI' : 'Sources only'}</span>}
          {loading ? 'Preparing briefing…' : error || (data && data.status !== 'generated') ?
            <button className="btn" type="button" onClick={() => setAttempt(i => i + 1)}><RefreshCw size={13}/> Retry</button>
            : <span title={data?.model}>{data?.cached ? 'Cached' : 'Updated'} {timestamp} · 30 min refresh</span>}
        </div>
      </header>
      <div className="brief-select" role="group" aria-label="Briefing topics">
        {sections.map(([key, title, Icon]) => (
          <button type="button" key={key} aria-pressed={active === key} onClick={() => setActive(key)}>
            <Icon size={15} aria-hidden="true"/>{title}
          </button>
        ))}
      </div>
      <div className="brief-body" aria-live="polite">
        <div>
          {error && <p className="brief-error">Could not refresh the briefing. {data ? 'The previous result is still shown.' : 'Try again or use the news feed below.'}</p>}
          {!data && loading && <p>Checking the latest Situation Room articles…</p>}
          {data && <>
            <p>{current.text || message}</p>
            {!ai && messages[data.status] && !current.sources.length && data.count > 0 && <p>{gaps[active]}</p>}
            {ai && <small>{active === 'actions' ? 'AI policy suggestion · No official endorsement' :
              active === 'watch' ? 'AI follow-up question' : 'AI analysis · Check the linked reporting'}</small>}
          </>}
        </div>
        {current?.sources.length > 0 && (
          <div className="brief-links">
            {current.sources.map(s => (
              <a key={s.url} href={s.url} target="_blank" rel="noopener noreferrer" title={s.title}>
                <span>
                  <small>{s.source} · {formatDate(s.date)}{active === 'sdg' && s.goals.length ? ' · ' + s.goals[0] : ''}</small>
                  <strong>{s.title}</strong>
                </span>
                <ArrowUpRight size={15} aria-hidden="true"/>
              </a>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
