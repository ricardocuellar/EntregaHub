import { useCallback, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useSession } from '../../session/SessionProvider';
import { getDeliverable, getDeliverables } from './api';
import { DeliverableForm } from './DeliverableForm';
import { VersionUpload } from './VersionUpload';
import { VersionHistory } from './VersionHistory';
import { Count, LoadError, Pagination, useLoad } from './historyUi';
import type { Deliverable, DeliveryVersion } from './types';

export function ProjectDeliverables({ project, projectPage, page }: {
  project: string;
  projectPage: number;
  page: number;
}) {
  const { user } = useSession();
  const canCreate = user?.role === 'administrador' || user?.role === 'colaborador';
  const [creating, setCreating] = useState(false);
  const [saved, setSaved] = useState<Deliverable | null>(null);
  const load = useCallback((signal: AbortSignal) => getDeliverables(project, page, signal), [project, page]);
  const { state, retry } = useLoad(load);
  const href = (page: number) => `/projects/${project}?page=${projectPage}&deliverablesPage=${page}`;
  return <section className="project-area" aria-labelledby="deliverables-heading">
    <h3 id="deliverables-heading">Entregables</h3>
    {canCreate && (creating
      ? <DeliverableForm project={project} onCancel={() => setCreating(false)} onSaved={row => {
        setCreating(false);
        setSaved(row);
        retry();
      }} />
      : <button type="button" onClick={() => { setSaved(null); setCreating(true); }}>Crear entregable</button>)}
    {saved && <p role="status">Entregable creado: <Link
      to={`/deliverables/${saved.id}?page=${projectPage}&deliverablesPage=${page}`}>{saved.title}</Link>.</p>}
    {state.status === 'loading' && <p role="status">Cargando entregables…</p>}
    {state.status === 'error' && <><LoadError error={state.error} retry={retry} />
      {page > 1 && <Link to={href(1)}>Ir a la primera página de entregables</Link>}</>}
    {state.status === 'ready' && <>
      {state.data.results.length === 0
        ? <p role="status">No hay entregables visibles para tu cuenta en este proyecto.</p>
        : <>
          <Count label="Entregables" page={page} count={state.data.count} length={state.data.results.length} />
          <ul className="project-list">
            {state.data.results.map(row => <li key={row.id} className="card project-card">
              <h4><Link to={`/deliverables/${row.id}?page=${projectPage}&deliverablesPage=${page}`}>{row.title}</Link></h4>
              <p>Fecha objetivo: <time dateTime={row.target_date}>{row.target_date}</time></p>
              <p className="project-description">{row.description || 'Sin descripción.'}</p>
            </li>)}
          </ul>
        </>}
      <Pagination data={state.data} page={page} href={href} label="Paginación de entregables" />
    </>}
  </section>;
}

function DeliverableDetail({ id, projectPage, deliverablesPage, versionsPage }: {
  id: string;
  projectPage: number;
  deliverablesPage: number;
  versionsPage: number;
}) {
  const { user } = useSession();
  const canUpload = user?.role === 'administrador' || user?.role === 'colaborador';
  const [refresh, setRefresh] = useState(0);
  const [saved, setSaved] = useState<DeliveryVersion | null>(null);
  const load = useCallback((signal: AbortSignal) => getDeliverable(id, signal), [id]);
  const { state, retry } = useLoad(load);
  const href = (page: number) => `/deliverables/${id}?page=${projectPage}&deliverablesPage=${deliverablesPage}&versionsPage=${page}`;
  return <section className="project-area" aria-label="Detalle de entregable">
    {state.status !== 'ready' && <Link className="back-link" to={`/projects?page=${projectPage}`}>Volver a proyectos</Link>}
    {state.status === 'loading' && <p role="status">Cargando entregable…</p>}
    {state.status === 'error' && <LoadError error={state.error} retry={retry} />}
    {state.status === 'ready' && <>
      <Link className="back-link"
        to={`/projects/${state.data.project}?page=${projectPage}&deliverablesPage=${deliverablesPage}`}>Volver al proyecto</Link>
      <article className="card project-detail">
        <h2>{state.data.title}</h2>
        <dl>
          <dt>Descripción</dt><dd className="project-description">{state.data.description || 'Sin descripción.'}</dd>
          <dt>Fecha objetivo</dt><dd><time dateTime={state.data.target_date}>{state.data.target_date}</time></dd>
          <dt>Fecha de creación</dt><dd><time dateTime={state.data.created_at}>
            {new Date(state.data.created_at).toLocaleString('es-MX')}</time></dd>
        </dl>
      </article>
      {saved && <p role="status">Versión {saved.number} creada como borrador.</p>}
      {canUpload && <VersionUpload deliverable={id} onSaved={version => {
        setSaved(version);
        setRefresh(value => value + 1);
      }} onHistoryChanged={() => setRefresh(value => value + 1)} />}
      <VersionHistory deliverable={id} page={versionsPage} refresh={refresh} href={href} onSubmitted={() => setRefresh(value => value + 1)} />
    </>}
  </section>;
}

export function positivePage(value: string | null) {
  const page = Number(value ?? '1');
  return Number.isSafeInteger(page) && page > 0 ? page : 1;
}

export function DeliverableArea() {
  const { id } = useParams<{ id: string }>();
  const [search] = useSearchParams();
  const { user } = useSession();
  const projectPage = positivePage(search.get('page'));
  const deliverablesPage = positivePage(search.get('deliverablesPage'));
  const versionsPage = positivePage(search.get('versionsPage'));
  // Remontar antes de los efectos elimina resultados, archivos y operaciones
  // pendientes de la cuenta/ruta/página anterior.
  const key = `${user?.id}:${id}:${projectPage}:${deliverablesPage}:${versionsPage}`;
  return id ? <DeliverableDetail key={key} id={id} projectPage={projectPage}
    deliverablesPage={deliverablesPage} versionsPage={versionsPage} /> : null;
}
