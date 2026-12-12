import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, apiErrorMessage } from '../../lib/http';
import { DELIVERIES_PAGE_SIZE } from './api';
import type { DeliveryVersion, Page } from './types';

export const statusNames: Record<DeliveryVersion['status'], string> = {
  borrador: 'Borrador', en_revision: 'En revisión', cambios_solicitados: 'Cambios solicitados', aprobada: 'Aprobada',
};

export function VersionStatus({ status }: { status: DeliveryVersion['status'] }) {
  return <span className="tag version-status" data-status={status}>{statusNames[status]}</span>;
}

export function HistoryMeta({ author, date }: { author: string; date: string }) {
  return <p className="history-meta"><span>Autor: <strong>{author}</strong></span>
    <time dateTime={date}>{new Date(date).toLocaleString('es-MX')}</time></p>;
}

export function HistoryMessage({ children }: { children: ReactNode }) {
  return <p className="history-message muted" role="status">{children}</p>;
}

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
  return <div className="card history-error">
    <p role="alert">{error instanceof ApiError && [403, 404].includes(error.status)
      ? 'Contenido no disponible o sin acceso. Si cambió la paginación, vuelve a la primera página.'
      : apiErrorMessage(error, 'No se pudo cargar el contenido. Inténtalo de nuevo.')}</p>
    <button type="button" onClick={retry}>Reintentar consulta</button>
  </div>;
}

type PaginationProps = {
  data: Page<unknown>;
  page: number;
  label: string;
} & ({ href: (page: number) => string; onPage?: never } | { href?: never; onPage: (page: number) => void });

export function Pagination({ data, page, href, onPage, label }: PaginationProps) {
  return <nav className="pagination" aria-label={label}>
    {data.previous && href
      ? <Link className="button secondary" to={href(Math.max(1, page - 1))} rel="prev">Anterior</Link>
      : <button type="button" className="secondary" disabled={!data.previous}
        onClick={() => onPage?.(Math.max(1, page - 1))}>Anterior</button>}
    <span role="status">Página {page} de {Math.max(1, Math.ceil(data.count / DELIVERIES_PAGE_SIZE))}</span>
    {data.next && href
      ? <Link className="button secondary" to={href(page + 1)} rel="next">Siguiente</Link>
      : <button type="button" className="secondary" disabled={!data.next}
        onClick={() => onPage?.(page + 1)}>Siguiente</button>}
  </nav>;
}

export function Count({ page, count, length, label }: { page: number; count: number; length: number; label: string }) {
  return <p className="muted" role="status">{label} {(page - 1) * DELIVERIES_PAGE_SIZE + 1}–
    {(page - 1) * DELIVERIES_PAGE_SIZE + length} de {count}.</p>;
}
