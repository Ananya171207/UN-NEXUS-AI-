import { apiGet, getDirectory } from './api';

// Fetch identity data immediately. Detailed statistics are fetched on selection.
export async function getCountries() {
  const rows = await getDirectory();
  return rows.map(c => ({ ...c, region: c.region || 'Unknown', indicators: {}, isSample: false }));
}

export async function getEvents({ signal } = {}) {
  const controller = new AbortController();
  const stop = () => controller.abort();
  const timeout = setTimeout(stop, 25000);
  signal?.addEventListener('abort', stop, { once: true });
  let rows;
  try {
    rows = await apiGet('/api/events', {signal: controller.signal});
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener('abort', stop);
  }
  if (!Array.isArray(rows)) throw new Error('Unexpected event response');
  return rows.filter(e => e?.id && e.title && e.severity && Number.isFinite(Date.parse(e.occurredAt))).map(e => ({
    ...e, summary: e.summary || '', source: e.source || 'Unknown source',
    url: /^https?:\/\//i.test(e.url || '') ? e.url : null, isSample: false,
  }));
}

export function getCountryProfile(countryCode, signal) {
  return apiGet(`/api/countries/${encodeURIComponent(countryCode)}/profile`, {signal});
}
