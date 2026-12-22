import { useCallback, useEffect, useMemo, useState } from 'react';

// Derive loading from the current request so a country change never shows stale rows.
export default function useAsync(fn) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState(null);
  const request = useMemo(() => ({ fn, attempt }), [fn, attempt]);
  useEffect(() => {
    const controller = new AbortController();
    const commit = (data, error) => {
      if (!controller.signal.aborted) setResult({ request, data, error });
    };
    Promise.resolve().then(() => {
      if (!controller.signal.aborted) return request.fn({ signal: controller.signal });
    }).then(data => commit(data, null)).catch(error => commit(null, error));
    return () => controller.abort();
  }, [request]);
  const reload = useCallback(() => setAttempt(n => n + 1), []);
  const loading = result?.request !== request;
  return { loading, data: loading ? null : result.data, error: loading ? null : result.error, reload };
}
