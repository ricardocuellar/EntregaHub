import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Navigate } from 'react-router-dom';
import { apiErrorMessage, fieldErrors } from '../../lib/http';
import { useSession } from '../../session/SessionProvider';
import { allPages, send } from './api';

type Client = { id: number; name: string };
type Role = 'administrador' | 'colaborador' | 'cliente';
type Account = {
  id: number;
  username: string;
  first_name: string;
  role: Role;
  organization: number | null;
  organization_name: string | null;
  is_active: boolean;
};
const roleNames: Record<Role, string> = {
  administrador: 'Administrador', colaborador: 'Colaborador', cliente: 'Cliente',
};

function errorMessage(error: unknown) {
  return apiErrorMessage(error, 'No se pudo completar la solicitud. Inténtalo de nuevo.');
}

// El bloqueo inmediato evita envíos duplicados antes del siguiente render.
function useSubmission(onBusyChange: (busy: boolean) => void, names: readonly string[]) {
  const sending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fields, setFields] = useState<Record<string, string[]>>({});
  async function submit(action: () => Promise<void>) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    onBusyChange(true);
    setError('');
    setFields({});
    try {
      await action();
    } catch (error) {
      const fields = fieldErrors(error, names);
      setFields(fields);
      setError(apiErrorMessage(error, 'No se pudo completar la solicitud. Inténtalo de nuevo.', fields));
    } finally {
      sending.current = false;
      setBusy(false);
      onBusyChange(false);
    }
  }
  return { busy, error, fields, submit };
}

function ClientForm({ client, onSaved, onCancel, onBusyChange }: {
  client: Client | null;
  onSaved: (client: Client) => void;
  onCancel: () => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [name, setName] = useState(client?.name ?? '');
  const { busy, error, fields, submit } = useSubmission(onBusyChange, ['name']);
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submit(async () => {
      const saved = await send<Client>(client ? `/api/clients/${client.id}/` : '/api/clients/',
        client ? 'PATCH' : 'POST', { name: name.trim() });
      setName('');
      onSaved(saved);
    });
  }
  return <section className="card">
    <h3>{client ? 'Editar cliente' : 'Crear cliente'}</h3>
    <form onSubmit={save} aria-busy={busy}>
      <fieldset disabled={busy} className="admin-fields">
        <label htmlFor="client-name">Nombre del cliente
          <input id="client-name" name="name" required maxLength={150}
            aria-invalid={!!fields.name?.length || undefined}
            aria-describedby={fields.name?.length ? 'client-name-errors' : undefined}
            value={name} onChange={event => setName(event.target.value)} />
        </label>
        {!!fields.name?.length && <div id="client-name-errors" role="alert">
          {fields.name.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <div className="row">
          <button type="submit">{busy ? 'Guardando…' : 'Guardar cliente'}</button>
          {client && <button type="button" className="secondary" onClick={onCancel}>Cancelar</button>}
        </div>
      </fieldset>
      {error && <p role="alert">{error}</p>}
    </form>
  </section>;
}

function AccountForm({ account, clients, onSaved, onCancel, onBusyChange }: {
  account: Account | null;
  clients: Client[];
  onSaved: (account: Account) => void;
  onCancel: () => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [username, setUsername] = useState(account?.username ?? '');
  const [firstName, setFirstName] = useState(account?.first_name ?? '');
  const [role, setRole] = useState<Role>(account?.role ?? 'cliente');
  const [organization, setOrganization] = useState(account?.organization?.toString() ?? '');
  const [active, setActive] = useState(account?.is_active ?? true);
  const [password, setPassword] = useState('');
  const { busy, error, fields, submit } = useSubmission(onBusyChange,
    ['username', 'first_name', ...(role === 'cliente' ? ['organization'] : []), ...(!account ? ['password'] : [])]);
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submit(async () => {
      const publicData = {
        username: username.trim(), first_name: firstName.trim(),
        organization: role === 'cliente' && organization ? Number(organization) : null,
      };
      try {
        const saved = await send<Account>(account ? `/api/users/${account.id}/` : '/api/users/',
          account ? 'PATCH' : 'POST', account
            ? { ...publicData, is_active: active }
            : { ...publicData, role, password });
        setUsername('');
        setFirstName('');
        setOrganization('');
        onSaved(saved);
      } finally {
        setPassword('');
      }
    });
  }
  return <section className="card">
    <h3>{account ? 'Editar cuenta' : 'Crear cuenta'}</h3>
    <form onSubmit={save} aria-busy={busy}>
      <fieldset disabled={busy} className="admin-fields">
        <label htmlFor="account-username">Usuario
          <input id="account-username" name="username" required maxLength={150} autoComplete="off"
            aria-invalid={!!fields.username?.length || undefined}
            aria-describedby={fields.username?.length ? 'account-username-errors' : undefined}
            value={username} onChange={event => setUsername(event.target.value)} />
        </label>
        {!!fields.username?.length && <div id="account-username-errors" role="alert">
          {fields.username.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <label htmlFor="account-name">Nombre público
          <input id="account-name" name="first_name" maxLength={150}
            aria-invalid={!!fields.first_name?.length || undefined}
            aria-describedby={fields.first_name?.length ? 'account-name-errors' : undefined}
            value={firstName} onChange={event => setFirstName(event.target.value)} />
        </label>
        {!!fields.first_name?.length && <div id="account-name-errors" role="alert">
          {fields.first_name.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        {account ? <p>Rol: {roleNames[account.role]} (se conserva)</p> :
          <label htmlFor="account-role">Rol
            <select id="account-role" name="role" value={role} onChange={event => {
              setRole(event.target.value as Role);
              setOrganization('');
            }}>
              {Object.entries(roleNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>}
        {role === 'cliente' && <label htmlFor="account-organization">Organización
          <select id="account-organization" name="organization" required value={organization}
            aria-invalid={!!fields.organization?.length || undefined}
            aria-describedby={fields.organization?.length ? 'account-organization-errors' : undefined}
            onChange={event => setOrganization(event.target.value)}>
            <option value="">Selecciona un cliente</option>
            {clients.map(client => <option key={client.id} value={client.id}>{client.name}</option>)}
          </select>
        </label>}
        {role === 'cliente' && !!fields.organization?.length && <div id="account-organization-errors" role="alert">
          {fields.organization.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        {role === 'cliente' && clients.length === 0 && <p role="status">Crea un cliente para poder asignar su organización.</p>}
        {account ? <label className="row" htmlFor="account-active">
          <input id="account-active" name="is_active" type="checkbox" checked={active}
            onChange={event => setActive(event.target.checked)} /> Cuenta activa
        </label> : <label htmlFor="account-password">Contraseña inicial
          <input id="account-password" name="password" type="password" autoComplete="new-password" required
            aria-invalid={!!fields.password?.length || undefined}
            aria-describedby={fields.password?.length ? 'account-password-errors' : undefined}
            value={password} onChange={event => setPassword(event.target.value)} />
        </label>}
        {!account && !!fields.password?.length && <div id="account-password-errors" role="alert">
          {fields.password.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <div className="row">
          <button type="submit">{busy ? 'Guardando…' : 'Guardar cuenta'}</button>
          {account && <button type="button" className="secondary" onClick={onCancel}>Cancelar</button>}
        </div>
      </fieldset>
      {error && <p role="alert">{error}</p>}
    </form>
  </section>;
}

function Administration({ page }: { page: 'clients' | 'users' }) {
  const [data, setData] = useState<{ clients: Client[]; accounts: Account[] } | null>(null);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [editing, setEditing] = useState<number | null>(null);
  const [success, setSuccess] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setData(null);
    setLoadError('');
    void Promise.all([
      allPages<Client>('/api/clients/', controller.signal),
      page === 'users' ? allPages<Account>('/api/users/', controller.signal) : Promise.resolve([]),
    ]).then(([clients, accounts]) => {
      if (active) setData({ clients, accounts });
    }, error => { if (active) setLoadError(errorMessage(error)); });
    return () => { active = false; controller.abort(); };
  }, [page, attempt]);

  function saved<T extends { id: number }>(rows: T[], item: T) {
    return rows.some(row => row.id === item.id)
      ? rows.map(row => row.id === item.id ? item : row) : [...rows, item];
  }
  function select(id: number | null) {
    setEditing(id);
    setSuccess('');
  }
  function submissionBusyChange(busy: boolean) {
    setBusy(busy);
    if (busy) setSuccess('');
  }
  return <section className="project-area" aria-labelledby="admin-heading">
    <h2 id="admin-heading">{page === 'clients' ? 'Clientes' : 'Cuentas'}</h2>
    {!data && !loadError && <p role="status">Cargando {page === 'clients' ? 'clientes' : 'cuentas y organizaciones'}…</p>}
    {loadError && <div className="card"><p role="alert">{loadError}</p>
      <button onClick={() => setAttempt(value => value + 1)}>Reintentar</button></div>}
    {success && <p role="status">{success}</p>}
    {data && (page === 'clients' ? <>
      <ClientForm key={editing ?? 'new'} client={data.clients.find(client => client.id === editing) ?? null}
        onBusyChange={submissionBusyChange} onCancel={() => select(null)} onSaved={client => {
          setData(current => current && { ...current, clients: saved(current.clients, client) });
          setEditing(null);
          setSuccess(editing === null ? 'Cliente creado.' : 'Cliente actualizado.');
        }} />
      <h3>Listado de clientes ({data.clients.length})</h3>
      {!data.clients.length && <p role="status">No hay clientes.</p>}
      <ul className="project-list">{data.clients.map(client => <li className="card project-card" key={client.id}>
        <h3>{client.name}</h3>
        <button type="button" className="secondary" disabled={busy} onClick={() => select(client.id)} aria-label={`Editar cliente ${client.name}`}>Editar</button>
      </li>)}</ul>
    </> : <>
      <AccountForm key={editing ?? 'new'} account={data.accounts.find(account => account.id === editing) ?? null}
        clients={data.clients} onBusyChange={submissionBusyChange} onCancel={() => select(null)} onSaved={account => {
          setData(current => current && { ...current, accounts: saved(current.accounts, account) });
          setEditing(null);
          setSuccess(editing === null ? 'Cuenta creada.' : 'Cuenta actualizada.');
        }} />
      <h3>Listado de cuentas ({data.accounts.length})</h3>
      {!data.accounts.length && <p role="status">No hay cuentas.</p>}
      <ul className="project-list">{data.accounts.map(account => <li className="card project-card" key={account.id}>
        <h3>{account.username}</h3>
        <p>Rol: {roleNames[account.role]}</p>
        <p>Organización: {account.organization_name ?? 'Sin organización'}</p>
        <p>Estado: {account.is_active ? 'Activa' : 'Inactiva'}</p>
        <button type="button" className="secondary" disabled={busy} onClick={() => select(account.id)} aria-label={`Editar cuenta ${account.username}`}>Editar</button>
      </li>)}</ul>
    </>)}
  </section>;
}

export function AdminPages({ page }: { page: 'clients' | 'users' }) {
  const { user } = useSession();
  if (!user) return <Navigate to="/login" replace />;
  if (user.role !== 'administrador') return <p role="alert">Solo el administrador puede abrir esta pantalla.</p>;
  return <Administration key={`${user.id}:${page}`} page={page} />;
}
