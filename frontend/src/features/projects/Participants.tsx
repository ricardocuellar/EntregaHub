import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError } from '../../lib/http';
import { allPages, send } from './api';
import type { Project } from './types';

type Role = 'administrador' | 'colaborador' | 'cliente';
type Account = {
  id: number; username: string; name: string; role: Role;
  organization: number | null; is_active: boolean;
};
type Participant = {
  id: number; user: number; username: string; name: string; role: Role; is_active: boolean;
};
const roleNames: Record<Role, string> = {
  administrador: 'Administrador', colaborador: 'Colaborador', cliente: 'Cliente',
};

function errorMessage(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 403) return 'Sin permiso o sesión caducada. Vuelve a iniciar sesión.';
    if (error.status === 404) return 'El proyecto o la asignación ya no están disponibles. Actualiza la lista.';
    if (error.data && typeof error.data === 'object') {
      const messages = Object.values(error.data).flatMap(value => Array.isArray(value) ? value : [value])
        .filter((value): value is string => typeof value === 'string');
      if (messages.length) return messages.join(' ');
    }
  }
  return 'No se pudo completar la solicitud. Inténtalo de nuevo.';
}

export function Participants({ project }: { project: Project }) {
  const path = `/api/projects/${project.id}/participants/`;
  const [data, setData] = useState<{ accounts: Account[]; participants: Participant[] } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const sending = useRef(false);
  const mutation = useRef<AbortController | null>(null);
  useEffect(() => () => mutation.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setData(null);
    setError('');
    setSelected('');
    void Promise.all([
      allPages<Account>('/api/users/', controller.signal),
      allPages<Participant>(path, controller.signal),
    ]).then(([accounts, participants]) => {
      if (active) setData({ accounts, participants });
    }, error => { if (active) setError(errorMessage(error)); });
    return () => { active = false; controller.abort(); };
  }, [path, attempt]);

  const eligible = data?.accounts.filter(account => account.is_active
    && (account.role === 'colaborador'
      || (account.role === 'cliente' && account.organization === project.organization))
    && !data.participants.some(participant => participant.user === account.id)) ?? [];

  async function change(method: 'POST' | 'DELETE', user: number) {
    if (sending.current || !data) return;
    sending.current = true;
    setBusy(true);
    setError('');
    setSuccess('');
    const controller = new AbortController();
    mutation.current = controller;
    try {
      await send(method === 'POST' ? path : `${path}${user}/`, method,
        method === 'POST' ? { user } : undefined, controller.signal);
      if (!controller.signal.aborted) {
        setSuccess(method === 'POST' ? 'Participante asignado.' : 'Asignación revocada.');
        setData(null);
        setAttempt(value => value + 1);
      }
    } catch (error) {
      if (!controller.signal.aborted) setError(errorMessage(error));
    } finally {
      sending.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function assign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (selected && eligible.some(account => account.id === Number(selected))) {
      void change('POST', Number(selected));
    }
  }

  return <section className="card" aria-labelledby="participants-heading" aria-busy={busy || (!data && !error)}>
    <h3 id="participants-heading">Participantes</h3>
    {success && <p role="status">{success}</p>}
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Cargando participantes y cuentas…</p>}
    <button type="button" className="secondary" disabled={busy || (!data && !error)}
      onClick={() => setAttempt(value => value + 1)}>Actualizar participantes</button>
    {data && <>
      <form onSubmit={assign}>
        <fieldset className="admin-fields" disabled={busy}>
          <label htmlFor="participant-user">Cuenta para asignar
            <select id="participant-user" name="user" required value={selected}
              onChange={event => setSelected(event.target.value)}>
              <option value="">Selecciona una cuenta</option>
              {eligible.map(account => <option key={account.id} value={account.id}>
                {account.name} ({account.username}) — {roleNames[account.role]}
              </option>)}
            </select>
          </label>
          <button type="submit" disabled={!selected || eligible.length === 0}>Asignar participante</button>
        </fieldset>
      </form>
      {eligible.length === 0 && <p role="status">No hay cuentas elegibles sin asignar.</p>}
      {data.participants.length === 0 ? <p>No hay participantes asignados.</p> :
        <ul className="project-list">
          {data.participants.map(participant => <li key={participant.id} className="row">
            <span>{participant.name} ({participant.username}) — {roleNames[participant.role]}
              {!participant.is_active && ' — Cuenta inactiva'}</span>
            <button type="button" className="secondary" disabled={busy}
              aria-label={`Revocar asignación de ${participant.username}`}
              onClick={() => void change('DELETE', participant.user)}>Revocar</button>
          </li>)}
        </ul>}
    </>}
    {busy && <p role="status">Guardando participantes…</p>}
  </section>;
}
