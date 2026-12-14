import { useCallback } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useSession } from '../../session/SessionProvider';
import { ReviewActions } from './ReviewActions';
import { CommentsPanel } from './CommentsPanel';
import { downloadHref, getVersion, getVersions } from './api';
import { Count, HistoryMessage, HistoryMeta, LoadError, Pagination, useLoad, VersionStatus } from './historyUi';
import type { DeliveryVersion } from './types';

function VersionMetadata({ version }: { version: DeliveryVersion }) {
  const download = downloadHref(version);
  return <>
    <p><VersionStatus status={version.status} /></p>
    <HistoryMeta author={version.author_name} date={version.created_at} />
    {download ? <a className="button secondary" href={download}>Descargar PDF</a>
      : <p role="alert">Enlace de descarga no disponible.</p>}
  </>;
}

function SelectedVersion({ deliverable, id, refresh, onSubmitted }: { deliverable: string; id: string; refresh: number; onSubmitted: () => void }) {
  const { user } = useSession();
  const load = useCallback((signal: AbortSignal) => getVersion(deliverable, id, signal), [deliverable, id, refresh]);
  const { state, retry } = useLoad(load);
  return <section className="card history-card selected-version" aria-label="Versión seleccionada"
    aria-busy={state.status === 'loading'}>
    {state.status === 'loading' && <HistoryMessage>Cargando versión seleccionada…</HistoryMessage>}
    {state.status === 'error' && <LoadError error={state.error} retry={retry} />}
    {state.status === 'ready' && <>
      <h4>V{state.data.number} seleccionada</h4>
      <VersionMetadata version={state.data} />
      {user && <ReviewActions version={state.data} role={user.role} onSubmitted={onSubmitted} />}
      {user && <CommentsPanel key={`${user.id}:${state.data.id}`} version={state.data} role={user.role} />}
    </>}
  </section>;
}

export function VersionHistory({ deliverable, page, refresh, href, onSubmitted }: {
  deliverable: string;
  page: number;
  refresh: number;
  onSubmitted: () => void;
  href: (page: number) => string;
}) {
  const [search] = useSearchParams();
  const selected = search.get('version');
  const versionHref = (id: string | null, targetPage = page) => {
    const url = new URL(href(targetPage), window.location.origin);
    if (id) url.searchParams.set('version', id);
    return url.pathname + url.search;
  };
  const load = useCallback((signal: AbortSignal) => getVersions(deliverable, page, signal), [deliverable, page, refresh]);
  const { state, retry } = useLoad(load);
  return <section className="project-area history-area" aria-labelledby="versions-heading"
    aria-busy={state.status === 'loading'}>
    <h3 id="versions-heading">Historial de versiones</h3>
    {selected && <>
      <SelectedVersion key={selected} deliverable={deliverable} id={selected} refresh={refresh} onSubmitted={onSubmitted} />
      <Link to={versionHref(null)}>Cerrar selección</Link>
    </>}
    {state.status === 'loading' && <HistoryMessage>Cargando versiones…</HistoryMessage>}
    {state.status === 'error' && <><LoadError error={state.error} retry={retry} />
      {page > 1 && <Link to={versionHref(selected, 1)}>Ir a la primera página de versiones</Link>}</>}
    {state.status === 'ready' && <>
      {state.data.results.length === 0 ? <HistoryMessage>No hay versiones visibles para tu cuenta.</HistoryMessage> : <>
        <Count label="Versiones" page={page} count={state.data.count} length={state.data.results.length} />
        <ul className="history-list">{state.data.results.map(version => {
          return <li key={version.id} className="card history-card" data-selected={selected === version.id || undefined}>
            <h4><Link to={versionHref(version.id)} aria-current={selected === version.id ? 'true' : undefined}>
              V{version.number}</Link></h4>
            <VersionMetadata version={version} />
          </li>;
        })}</ul>
      </>}
      <Pagination data={state.data} page={page} href={page => versionHref(selected, page)} label="Paginación de versiones" />
    </>}
  </section>;
}
