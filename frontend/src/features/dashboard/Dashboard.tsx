import { useCallback } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useSession } from '../../session/SessionProvider';
import { Count, HistoryMessage, HistoryMeta, LoadError, Pagination, statusNames, useLoad, VersionStatus } from '../deliveries/historyUi';
import { getDeliverable, getVersion } from '../deliveries/api';
import { positivePage } from '../deliveries/DeliverableArea';
import { getDashboard } from './api';
import type { Activity } from './types';

const href = (page: number) => `/dashboard?page=${page}`;

function ActivityVersion({ item }: { item: Activity }) {
  const load = useCallback(async (signal: AbortSignal) => {
    const [deliverable, version] = await Promise.all([
      getDeliverable(item.deliverable, signal), getVersion(item.deliverable, item.version, signal),
    ]);
    return { deliverable, version };
  }, [item.deliverable, item.version]);
  const { state, retry } = useLoad(load);
  return <div aria-busy={state.status === 'loading'}>
    {state.status === 'loading' && <HistoryMessage>Cargando contexto de versión…</HistoryMessage>}
    {state.status === 'error' && <LoadError error={state.error} retry={retry} />}
    {state.status === 'ready' && <div className="history-heading">
      <h4>{state.data.deliverable.title} · V{state.data.version.number}</h4>
      <VersionStatus status={state.data.version.status} />
    </div>}
  </div>;
}

function DashboardContent({ page, role }: { page: number; role: string }) {
  const load = useCallback((signal: AbortSignal) => getDashboard(page, signal), [page]);
  const { state, retry } = useLoad(load);
  return <section className="project-area history-area" aria-labelledby="dashboard-heading"
    aria-busy={state.status === 'loading'}>
    <h2 id="dashboard-heading">Resumen</h2>
    {state.status === 'loading' && <HistoryMessage>Cargando resumen…</HistoryMessage>}
    {state.status === 'error' && <><LoadError error={state.error} retry={retry} />
      {page > 1 && <Link to={href(1)}>Ir a la primera página de actividad</Link>}</>}
    {state.status === 'ready' && <>
      <div className="dashboard-summary">
        <article className="card"><h3>Proyectos</h3><p className="summary-count">{state.data.projects_count}</p>
          <Link to="/projects">Ver proyectos</Link></article>
        <article className="card"><h3>Entregables</h3><p className="summary-count">{state.data.deliverables_count}</p></article>
        <article className="card"><h3>Versiones por estado</h3><dl className="status-counts">
          {Object.entries(statusNames).filter(([status]) => role !== 'cliente' || status !== 'borrador')
            .map(([status, name]) => <div key={status}><dt>{name}</dt>
              <dd>{state.data.versions_by_status[status as keyof typeof statusNames]}</dd></div>)}
        </dl></article>
      </div>
      <h3>Actividad reciente</h3>
      {state.data.activity.results.length === 0
        ? <HistoryMessage>No hay actividad visible para tu cuenta.</HistoryMessage>
        : <><Count label="Actividad" page={page} count={state.data.activity.count} length={state.data.activity.results.length} />
          <ul className="history-list">{state.data.activity.results.map(item => <li
            className="card history-card" key={`${item.kind}:${item.id}`}>
            <ActivityVersion item={item} />
            <p>{item.actor_name} {item.kind === 'version' ? 'creó una versión' : item.kind === 'submission' ? 'envió una versión a revisión' : item.kind === 'decision' ? 'registró una decisión' : 'publicó un comentario'}.</p>
            <HistoryMeta author={item.actor_name} date={item.created_at} />
            <div className="row history-actions"><Link to={`/deliverables/${item.deliverable}?version=${item.version}`}>Ver versión</Link>
              <Link to={`/deliverables/${item.deliverable}`}>Ver entregable</Link></div>
          </li>)}</ul></>}
      <Pagination data={state.data.activity} page={page} href={href} label="Paginación de actividad" />
    </>}
  </section>;
}

export function Dashboard() {
  const { user } = useSession();
  const [search] = useSearchParams();
  const page = positivePage(search.get('page'));
  // Remount immediately on account/page changes: discard data and abort old loads.
  return user ? <DashboardContent key={`${user.id}:${user.role}:${page}`} page={page} role={user.role} /> : null;
}
