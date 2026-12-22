// The packaged site and API share an origin. In dev Vite proxies /api.
export const API_BASE_URL = (import.meta.env.VITE_API_URL || window.location.origin).replace(/\/+$/, '');
export const RESEARCH_API_BASE_URL = API_BASE_URL;
export async function apiGet(path, options = {}) {
  const response = await fetch(API_BASE_URL + path, { signal: options.signal });
  const data = await response.json().catch(() => null);
  if (!response.ok || data == null) {
    const detail = data?.detail || data?.error?.message;
    throw new Error(typeof detail === 'string' ? detail : `The server returned HTTP ${response.status}. Please retry.`);
  }
  return data;
}
export const checkHealth = () => apiGet('/api/health');
export const getDirectory = () => apiGet('/api/directory');
export const getFeedStatus = () => apiGet('/api/events/status');
