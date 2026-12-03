export class ApiError extends Error {
  constructor(public status: number, message: string, public data: unknown = null) { super(message); }
}

export function fieldErrors(error: unknown, names: readonly string[]): Record<string, string[]> {
  if (!(error instanceof ApiError) || error.status !== 400
      || !error.data || typeof error.data !== 'object') return {};
  const data = error.data as Record<string, unknown>;
  return Object.fromEntries(names.map(name => {
    const value = data[name];
    return [name, Array.isArray(value)
      ? value.filter((message): message is string => typeof message === 'string' && message.trim().length > 0)
      : []];
  }));
}

export function apiErrorMessage(error: unknown, fallback: string, fields: Record<string, string[]> = {}) {
  if (error instanceof ApiError) {
    if (error.status === 403) return 'Sin permiso o sesión caducada. Vuelve a iniciar sesión.';
    if (error.data && typeof error.data === 'object') {
      const messages = Object.entries(error.data).flatMap(([field, value]) => {
        if (fields[field]?.length) return [];
        return (Array.isArray(value) ? value : [value])
          .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
          .map(item => `${field}: ${item}`);
      });
      if (messages.length) return messages.join(' ');
    }
  }
  return Object.values(fields).some(messages => messages.length) ? '' : fallback;
}

let csrfToken: string | null = null;
let csrfRequest: Promise<void> | null = null;

async function ensureCsrf() {
  if (csrfToken) return;
  if (!csrfRequest) {
    csrfRequest = api<{ csrfToken: string }>('/api/auth/csrf/')
      .then(() => undefined)
      .finally(() => { csrfRequest = null; });
  }
  await csrfRequest;
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const url = new URL(path, window.location.origin);
  if (!path.startsWith('/api/') || url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) {
    throw new Error('La API debe usar rutas internas /api/.');
  }
  const headers = new Headers(options.headers);
  if (!['GET', 'HEAD', 'OPTIONS'].includes((options.method ?? 'GET').toUpperCase())) {
    await ensureCsrf();
    headers.set('X-CSRFToken', csrfToken!);
  }
  const response = await fetch(url, {...options, headers, credentials: 'same-origin', redirect: 'error', cache: 'no-store'});
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, data?.detail ?? 'No se pudo completar la solicitud.', data);
  if (['/api/auth/csrf/', '/api/auth/login/', '/api/auth/logout/'].includes(url.pathname) && typeof data?.csrfToken === 'string') {
    csrfToken = data.csrfToken;
  }
  return data as T;
}
