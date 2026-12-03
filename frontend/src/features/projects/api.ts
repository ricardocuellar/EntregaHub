import { api } from '../../lib/http';
import type { Page, Project } from './types';

export const PROJECTS_PAGE_SIZE = 20;

export function getProjects(page: number, signal?: AbortSignal) {
  return api<Page<Project>>(`/api/projects/?page=${page}`, { signal });
}

export function getProject(id: string, signal?: AbortSignal) {
  return api<Project>(`/api/projects/${encodeURIComponent(id)}/`, { signal });
}

export function send<T>(
  path: string,
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  data: unknown,
  signal?: AbortSignal,
) {
  return api<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
    signal,
  });
}

// Las opciones administrativas pueden abarcar varias páginas. No enviar la
// sesión a un origen externo ni permitir ciclos en los enlaces de paginación.
export async function allPages<T>(path: string, signal?: AbortSignal): Promise<T[]> {
  const results: T[] = [];
  const visited = new Set<string>();
  let next: string | null = path;
  let base = window.location.origin;
  while (next !== null) {
    const url = new URL(next, base);
    if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')
        || url.username || url.password || url.hash) {
      throw new Error('La paginación debe usar la API del mismo origen.');
    }
    if (visited.has(url.href)) throw new Error('La paginación contiene un ciclo.');
    visited.add(url.href);
    const page = await api<Page<T>>(`${url.pathname}${url.search}`, { signal });
    results.push(...page.results);
    next = page.next;
    base = url.href;
  }
  return results;
}
