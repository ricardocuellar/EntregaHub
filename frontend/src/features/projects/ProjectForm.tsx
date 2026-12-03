import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError } from '../../lib/http';
import { allPages, send } from './api';
import type { Project } from './types';

type Client = { id: number; name: string };

function errorMessage(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 403) return 'Sin permiso o sesión caducada. Vuelve a iniciar sesión.';
    if (error.data && typeof error.data === 'object') {
      const labels: Record<string, string> = {
        organization: 'Organización', title: 'Título', description: 'Descripción',
      };
      const messages = Object.entries(error.data).flatMap(([field, value]) =>
        (Array.isArray(value) ? value : [value])
          .filter((item): item is string => typeof item === 'string')
          .map(item => `${labels[field] ?? field}: ${item}`));
      if (messages.length) return messages.join(' ');
    }
  }
  return 'No se pudo guardar el proyecto. Inténtalo de nuevo.';
}

export function ProjectForm({ project, onSaved, onCancel }: {
  project?: Project;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [organization, setOrganization] = useState('');
  const [title, setTitle] = useState(project?.title ?? '');
  const [description, setDescription] = useState(project?.description ?? '');
  const [clients, setClients] = useState<Client[] | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const sending = useRef(false);

  useEffect(() => {
    if (project) return;
    const controller = new AbortController();
    let active = true;
    setLoadError(false);
    void allPages<Client>('/api/clients/', controller.signal).then(
      data => { if (active) setClients(data); },
      () => { if (active) setLoadError(true); },
    );
    return () => { active = false; controller.abort(); };
  }, [project, attempt]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending.current) return;
    if (!title.trim()) {
      setError('Título: escribe al menos un carácter distinto de espacios.');
      return;
    }
    sending.current = true;
    setBusy(true);
    setError('');
    try {
      const fields = { title: title.trim(), description: description.trim() };
      await send<Project>(project ? `/api/projects/${project.id}/` : '/api/projects/',
        project ? 'PATCH' : 'POST', project ? fields : { ...fields, organization: Number(organization) });
      onSaved();
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return <section className="card" aria-labelledby="project-form-heading">
    <h3 id="project-form-heading">{project ? 'Editar proyecto' : 'Crear proyecto'}</h3>
    <form onSubmit={save} aria-busy={busy}>
      <fieldset disabled={busy} className="admin-fields">
        {project ? <label htmlFor="project-organization">Organización
          <input id="project-organization" value={project.organization_name} disabled />
          <small>La organización se conserva después de crear el proyecto.</small>
        </label> : <>
          <label htmlFor="project-organization">Organización
            <select id="project-organization" name="organization" required value={organization}
              disabled={clients === null || clients.length === 0}
              onChange={event => setOrganization(event.target.value)}>
              <option value="">Selecciona un cliente</option>
              {clients?.map(client => <option key={client.id} value={client.id}>{client.name}</option>)}
            </select>
          </label>
          {clients === null && !loadError && <p role="status">Cargando organizaciones…</p>}
          {loadError && <div><p role="alert">No se pudieron cargar las organizaciones.</p>
            <button type="button" className="secondary" onClick={() => setAttempt(value => value + 1)}>Reintentar</button>
          </div>}
          {clients?.length === 0 && <p role="status">Crea un cliente para poder crear un proyecto.</p>}
        </>}
        <label htmlFor="project-title">Título
          <input id="project-title" name="title" required maxLength={150}
            value={title} onChange={event => setTitle(event.target.value)} />
        </label>
        <label htmlFor="project-description">Descripción (opcional)
          <textarea id="project-description" name="description" maxLength={2000} rows={5}
            value={description} onChange={event => setDescription(event.target.value)} />
        </label>
        <div className="row">
          <button type="submit" disabled={!project && (!clients?.length || !organization)}>
            {busy ? 'Guardando…' : 'Guardar proyecto'}
          </button>
          <button type="button" className="secondary" onClick={onCancel}>Cancelar</button>
        </div>
      </fieldset>
      {error && <p role="alert">{error}</p>}
    </form>
  </section>;
}
