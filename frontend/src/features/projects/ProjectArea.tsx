import { useCallback, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { ApiError } from '../../lib/http';
import { useSession } from '../../session/SessionProvider';
import { getProject, getProjects, PROJECTS_PAGE_SIZE } from './api';
import { ProjectForm } from './ProjectForm';
import { Participants } from './Participants';
import { positivePage, ProjectDeliverables } from '../deliveries/DeliverableArea';

type LoadState<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; error: unknown };

function useLoad<T>(load: (signal: AbortSignal) => Promise<T>) {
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
    return () => {
      active = false;
      controller.abort();
    };
  }, [load, attempt]);
  return { state, retry: () => setAttempt(value => value + 1) };
}

function LoadError({ message, retry }: { message: string; retry: () => void }) {
  return <div className="card">
    <p role="alert">{message}</p>
    <button type="button" onClick={retry}>Reintentar</button>
  </div>;
}

function ProjectList({ page }: { page: number }) {
  const { user } = useSession();
  const [creating, setCreating] = useState(false);
  const [success, setSuccess] = useState('');
  const load = useCallback((signal: AbortSignal) => getProjects(page, signal), [page]);
  const { state, retry } = useLoad(load);
  return <section className="project-area" aria-labelledby="projects-heading">
    <h2 id="projects-heading">Proyectos</h2>
    {user?.role === 'administrador' && (creating
      ? <ProjectForm onCancel={() => setCreating(false)} onSaved={() => {
        setCreating(false);
        setSuccess('Proyecto creado.');
        retry();
      }} />
      : <button type="button" onClick={() => { setSuccess(''); setCreating(true); }}>Crear proyecto</button>)}
    {success && <p role="status">{success}</p>}
    {state.status === 'loading' && <p role="status">Cargando proyectos…</p>}
    {state.status === 'error' && <LoadError
      message="No se pudieron cargar los proyectos. Inténtalo de nuevo." retry={retry} />}
    {state.status === 'ready' && <>
      {state.data.results.length === 0
        ? <div className="card"><p role="status">No hay proyectos disponibles para tu cuenta.</p></div>
        : <>
          <p className="muted" role="status">
            Proyectos {(page - 1) * PROJECTS_PAGE_SIZE + 1}–{(page - 1) * PROJECTS_PAGE_SIZE + state.data.results.length} de {state.data.count}.
          </p>
          <ul className="project-list">
            {state.data.results.map(project => <li key={project.id} className="card project-card">
              <p className="muted">{project.organization_name}</p>
              <h3><Link to={`/projects/${project.id}?page=${page}`}>{project.title}</Link></h3>
              <p className="project-description">{project.description || 'Sin descripción.'}</p>
            </li>)}
          </ul>
        </>}
      <nav className="pagination" aria-label="Paginación de proyectos">
        {state.data.previous
          ? <Link className="button secondary" to={`/projects?page=${Math.max(1, page - 1)}`} rel="prev">Anterior</Link>
          : <button type="button" className="secondary" disabled>Anterior</button>}
        <span>Página {page} de {Math.max(1, Math.ceil(state.data.count / PROJECTS_PAGE_SIZE))}</span>
        {state.data.next
          ? <Link className="button secondary" to={`/projects?page=${page + 1}`} rel="next">Siguiente</Link>
          : <button type="button" className="secondary" disabled>Siguiente</button>}
      </nav>
    </>}
  </section>;
}

function ProjectDetail({ id, page, deliverablesPage }: { id: string; page: number; deliverablesPage: number }) {
  const { user } = useSession();
  const [editing, setEditing] = useState(false);
  const [success, setSuccess] = useState('');
  const load = useCallback((signal: AbortSignal) => getProject(id, signal), [id]);
  const { state, retry } = useLoad(load);
  const unavailable = state.status === 'error' && state.error instanceof ApiError
    && [403, 404].includes(state.error.status);
  return <section className="project-area" aria-label="Detalle de proyecto">
    <Link className="back-link" to={`/projects?page=${page}`}>Volver a proyectos</Link>
    {success && <p role="status">{success}</p>}
    {state.status === 'loading' && <p role="status">Cargando proyecto…</p>}
    {state.status === 'error' && <LoadError retry={retry} message={unavailable
      ? 'Proyecto no disponible o sin acceso'
      : 'No se pudo cargar el proyecto. Inténtalo de nuevo.'} />}
    {state.status === 'ready' && <article className="card project-detail">
      {user?.role === 'administrador' && editing ? <ProjectForm project={state.data}
        onCancel={() => setEditing(false)} onSaved={() => {
          setEditing(false);
          setSuccess('Proyecto actualizado.');
          retry();
        }} /> : <>
      <h2>{state.data.title}</h2>
      {user?.role === 'administrador' && <button type="button" className="secondary"
        onClick={() => { setSuccess(''); setEditing(true); }}>Editar proyecto</button>}
      <dl>
        <dt>Organización</dt><dd>{state.data.organization_name}</dd>
        <dt>Fecha de creación</dt><dd><time dateTime={state.data.created_at}>
          {new Date(state.data.created_at).toLocaleString('es-MX')}
        </time></dd>
        <dt>Descripción</dt><dd className="project-description">{state.data.description || 'Sin descripción.'}</dd>
      </dl>
      </>}
    </article>}
    {state.status === 'ready' && user?.role === 'administrador'
      && <Participants key={state.data.id} project={state.data} />}
    {state.status === 'ready' && <ProjectDeliverables project={state.data.id}
      projectPage={page} page={deliverablesPage} />}
  </section>;
}

export function ProjectArea() {
  const { id } = useParams<{ id: string }>();
  const [search] = useSearchParams();
  const session = useSession();
  const requestedPage = Number(search.get('page') ?? '1');
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  const deliverablesPage = positivePage(search.get('deliverablesPage'));
  // Reiniciar también antes del efecto evita mostrar datos de la ruta anterior
  // durante el primer render de otra ruta o de otra cuenta.
  const key = `${session.user?.id}:${id ?? 'list'}:${page}:${deliverablesPage}`;
  return id === undefined
    ? <ProjectList key={key} page={page} />
    : <ProjectDetail key={key} id={id} page={page} deliverablesPage={deliverablesPage} />;
}
