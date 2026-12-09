import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, apiErrorMessage } from '../../lib/http';
import { DELIVERIES_PAGE_SIZE } from './api';
import type { Page } from './types';

type LoadState<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; error: unknown };

export function useLoad<T>(load: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState<LoadState<T>>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setState({ status: 'loading' });
    void load(controller.signal).then(
      data => { if (active) setState({ status: 'ready', data }); },
      error => { if (active) setState({ status: 'error', error }); },
    );
    return () => { active = false; controller.abort(); };
  }, [load, attempt]);
  return { state, retry: () => setAttempt(value => value + 1) };
}

export function LoadError({ error, retry }: { error: unknown; retry: () => void }) {
  return <div className="card">
    <p role="alert">{error instanceof ApiError && [403, 404].includes(error.status)
      ? 'Contenido no disponible o sin acceso. Si cambió la paginación, vuelve a la primera página.'
      : apiErrorMessage(error, 'No se pudo cargar el contenido. Inténtalo de nuevo.')}</p>
    <button type="button" onClick={retry}>Reintentar consulta</button>
  </div>;
}

export function Pagination({ data, page, href, label }: {
  data: Page<unknown>;
  page: number;
  href: (page: number) => string;
  label: string;
}) {
  return <nav className="pagination" aria-label={label}>
    {data.previous
      ? <Link className="button secondary" to={href(Math.max(1, page - 1))} rel="prev">Anterior</Link>
      : <button type="button" className="secondary" disabled>Anterior</button>}
    <span>Página {page} de {Math.max(1, Math.ceil(data.count / DELIVERIES_PAGE_SIZE))}</span>
    {data.next
      ? <Link className="button secondary" to={href(page + 1)} rel="next">Siguiente</Link>
      : <button type="button" className="secondary" disabled>Siguiente</button>}
  </nav>;
}

export function Count({ page, count, length, label }: { page: number; count: number; length: number; label: string }) {
  return <p className="muted" role="status">{label} {(page - 1) * DELIVERIES_PAGE_SIZE + 1}–
    {(page - 1) * DELIVERIES_PAGE_SIZE + length} de {count}.</p>;
}
