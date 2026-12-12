import { useCallback } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useSession } from '../../session/SessionProvider';
import { Count, LoadError, Pagination, useLoad } from '../deliveries/historyUi';
import { positivePage } from '../deliveries/DeliverableArea';
import { getDashboard } from './api';
import type { DashboardData } from './types';

const statusNames: Record<keyof DashboardData['versions_by_status'], string> = {
  borrador: 'Borrador', en_revision: 'En revisión', cambios_solicitados: 'Cambios solicitados', aprobada: 'Aprobada',
};
const href = (page: number) => `/dashboard?page=${page}`;

function DashboardContent({ page, role }: { page: number; role: string }) {
  const load = useCallback((signal: AbortSignal) => getDashboard(page, signal), [page]);
  const { state, retry } = useLoad(load);
  return <section className="project-area" aria-labelledby="dashboard-heading">
    <h2 id="dashboard-heading">Resumen</h2>
    {state.status === 'loading' && <p role="status">Cargando resumen…</p>}
    {state.status === 'error' && <><LoadError error={state.error} retry={retry} />
      {page > 1 && <Link to={href(1)}>Ir a la primera página de actividad</Link>}</>}
    {state.status === 'ready' && <>
      <div className="project-list">
        <article className="card"><h3>Proyectos</h3><p>{state.data.projects_count}</p>
          <Link to="/projects">Ver proyectos</Link></article>
        <article className="card"><h3>Entregables</h3><p>{state.data.deliverables_count}</p></article>
        <article className="card"><h3>Versiones por estado</h3><dl>
          {Object.entries(statusNames).filter(([status]) => role !== 'cliente' || status !== 'borrador')
            .map(([status, name]) => <div key={status}><dt>{name}</dt>
              <dd>{state.data.versions_by_status[status as keyof typeof statusNames]}</dd></div>)}
        </dl></article>
      </div>
      <h3>Actividad reciente</h3>
      {state.data.activity.results.length === 0
        ? <p role="status">No hay actividad visible para tu cuenta.</p>
        : <><Count label="Actividad" page={page} count={state.data.activity.count} length={state.data.activity.results.length} />
          <ul className="project-list">{state.data.activity.results.map(item => <li
            className="card project-card" key={`${item.kind}:${item.id}`}>
            <p>{item.actor_name} {item.kind === 'version' ? 'creó una versión' : 'publicó un comentario'}.</p>
            <p><time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString('es-MX')}</time></p>
            <Link to={`/deliverables/${item.deliverable}?version=${item.version}`}>Ver versión</Link>
            {' · '}<Link to={`/deliverables/${item.deliverable}`}>Ver entregable</Link>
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
