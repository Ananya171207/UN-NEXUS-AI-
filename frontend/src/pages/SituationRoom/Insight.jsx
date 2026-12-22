import { useState } from 'react';
import { apiGet } from '../../services/api';

// Only request optional model analysis when the user opens it.
export default function Insight({path, label}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function load() {
    setLoading(true);
    setError('');
    try { setData(await apiGet(path)); }
    catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }

  const result = data?.interpretation || data?.narrative || data?.summary;
  return <div className="signal-row">
    <button type="button" className="btn" disabled={loading}
      onClick={data ? () => setData(null) : load}>
      {loading ? 'Checking sources…' : data ? 'Hide insights' : label}
    </button>
    {error && <p role="alert">{error}</p>}
    {data && <div aria-live="polite">
      <p>{result?.text && result.aiGenerated ? 'AI interpretation' : 'Source information'} · {data.aiStatus || result?.status || 'available'}</p>
      {result?.text && <p>{result.text}</p>}
      {result?.challenges?.map(c => <p key={c.text}>{c.text}</p>)}
      {data.facts?.slice(0,4).map(f => <p key={f.id}>{f.text}</p>)}
      {data.sdgs?.map(s => <p key={s.sdg}>SDG {s.sdg} · {s.name} — {s.reason}</p>)}
      {data.sdgNote && <small>{data.sdgNote}</small>}
      {data.development && <p>{data.development.region} · {data.development.total} events across the full regional feed.</p>}
      {result?.text && result.aiGenerated && <small>AI-generated interpretation. Check the sources before relying on it.</small>}
    </div>}
  </div>;
}
