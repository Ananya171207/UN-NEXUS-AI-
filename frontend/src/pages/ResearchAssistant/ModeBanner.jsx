import { AlertTriangle, Info } from 'lucide-react';
import Accordion from '../../components/common/Accordion';
import useAsync from '../../hooks/useAsync';
import { getResearchStatus } from '../../services/researchService';

const loadStatus = () => getResearchStatus();

// Always visible: says plainly whether the research backend is reachable and configured.
export default function ModeBanner() {
  const { data, error, loading, reload } = useAsync(loadStatus);

  if (loading) {
    return (
      <div className="mode-banner live" role="status">
        <Info size={15} />
        <div><strong>Checking the research service…</strong></div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="mode-banner demo" role="alert">
        <AlertTriangle size={15} />
        <div>
          <strong>Research service unavailable</strong>
          <p>{error.message}</p>
          <button type="button" className="btn" onClick={reload}>Check again</button>
        </div>
      </div>
    );
  }

  if (!data.ready) {
    return (
      <div className="mode-banner demo" role="alert">
        <AlertTriangle size={15} />
        <div>
          <strong>Web research needs setup</strong>
          <p>Try “Hello” or “What are the SDGs?” in Auto mode. {data.ai?.configured && 'Quick AI answers are available.'} {data.problems.join('. ')}.</p>
          <Accordion title="How to fix it">
            <ul className="plain-list">
              <li>Open <code>backend/.env</code>. If missing, create it from <code>.env.example</code>.</li>
              <li>Set {data.missing.map((name) => <code key={name}>{name} </code>)} to your own keys.</li>
              <li>Restart the backend, then <button type="button" className="btn btn-ghost" onClick={reload}>check again</button>.</li>
            </ul>
          </Accordion>
        </div>
      </div>
    );
  }

  return (
    <div className="mode-banner live" role="status">
      <Info size={15} />
      <div>
        <strong>Connected to the research service</strong>
        <p>Auto gives short replies to simple questions. Choose Research with sources to search via {data.search.provider} and analyse the evidence with {data.ai.model}.</p>
      </div>
    </div>
  );
}
