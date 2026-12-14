import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { decisionAttemptKey, readDecisionAttempt, writeDecisionAttempt } from '../src/features/deliveries/decisionAttempt';
import { DeliverableArea } from '../src/features/deliveries/DeliverableArea';
import type { Comment, Decision, DeliveryVersion } from '../src/features/deliveries/types';
import { SessionProvider, useSession } from '../src/session/SessionProvider';

// Open /tests/comment-access.html in the current Vite server. Real React DOM,
// routing, session, HTTP client and aborts; only fetch is replaced, before mount.
// All HTTP responses are fixtures; normal data and authentication are untouched.
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.querySelector<HTMLDivElement>('#fixture')!;
const results = document.querySelector<HTMLPreElement>('#results')!;
const deliverable = '00000000-0000-4000-8000-000000000010';
const team = { id: '00000000-0000-4000-8000-000000000001', username: 'equipo.fixture', name: 'Equipo', role: 'colaborador' };
const client = { id: '00000000-0000-4000-8000-000000000002', username: 'cliente.fixture', name: 'Cliente', role: 'cliente' };
const version: DeliveryVersion = {
  id: '00000000-0000-4000-8000-000000000020', deliverable, number: 1,
  author: team.id, author_name: team.name, created_at: '2026-12-01T10:00:00Z', status: 'en_revision',
  download_url: '/api/versions/00000000-0000-4000-8000-000000000020/download/',
  submitted_by: null, submitted_at: null, decision: null,
};
const nextVersion = { ...version, id: '00000000-0000-4000-8000-000000000021', number: 2 };
const comment = (v = version, text = 'Comentario previo visible'): Comment => ({
  id: '00000000-0000-4000-8000-000000000030', version: v.id, author: client.id,
  author_name: client.name, created_at: v.created_at, text, is_internal: false,
});
const page = (rows: unknown[]) => ({ count: rows.length, results: rows, next: null, previous: null });
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { 'Content-Type': 'application/json' },
});
const deferred = () => {
  let resolve!: (response: Response) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<Response>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
type Request = { url: URL; options: RequestInit };
let requests: Request[] = [];
let intercept: ((request: Request) => Promise<Response> | Response | undefined) | undefined;
let serverUser = team;
let versions: DeliveryVersion[] = [];
let root: Root | undefined;
let switchAccount: (user: typeof team) => Promise<void>;
let logoutAccount: () => Promise<void>;
let selectVersion: (id: string, targetDeliverable?: string) => void;

window.fetch = async (input, options = {}) => {
  const url = new URL(String(input), window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) throw Error(`Petición inesperada: ${url}`);
  const request = { url, options };
  requests.push(request);
  const replacement = intercept?.(request);
  if (replacement) return replacement; // Deliberately ignore aborts to test late results.
  if (url.pathname === '/api/auth/me/') return response({ user: serverUser });
  if (url.pathname === '/api/auth/csrf/') return response({ csrfToken: 'csrf-fixture' });
  if (url.pathname === '/api/auth/logout/') return response({ csrfToken: 'csrf-fixture' });
  if (url.pathname === '/api/auth/login/') return response({ user: serverUser, csrfToken: 'csrf-fixture' });
  if (url.pathname === `/api/deliverables/${deliverable}/`) return response({
    id: deliverable, project: '00000000-0000-4000-8000-000000000040', title: 'Entrega de prueba',
    description: '', target_date: '2026-12-12', created_by: team.id, created_at: version.created_at,
  });
  if (url.pathname === `/api/deliverables/${deliverable}/versions/`) return response(page(versions));
  for (const v of versions) {
    if (url.pathname === `/api/versions/${v.id}/`) return response(v);
    if (url.pathname === `/api/versions/${v.id}/comments/`) {
      if (options.method === 'POST') return response({ ...comment(v), text: JSON.parse(String(options.body)).text }, 201);
      return response(page([comment(v)]));
    }
  }
  throw Error(`Endpoint sin fixture: ${url.pathname}`);
};

function Fixture() {
  const session = useSession();
  const navigate = useNavigate();
  switchAccount = async user => { serverUser = user; await session.login(user.username, 'contraseña-ficticia'); };
  logoutAccount = session.logout;
  selectVersion = (id, targetDeliverable = deliverable) => navigate(`/deliverables/${targetDeliverable}?version=${id}`);
  return session.user ? <DeliverableArea /> : <p>Comprobando sesión de fixture…</p>;
}
function assert(value: unknown, message: string): asserts value {
  if (!value) throw Error(message);
}
const contents = () => host.textContent ?? '';
const panel = () => host.querySelector<HTMLElement>('[aria-label="Comentarios de la versión"]');
const has = (text: string) => contents().includes(text);
async function flush() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); }); }
async function until(predicate: () => unknown) {
  for (let i = 0; i < 100; i++) { if (predicate()) return; await flush(); }
  throw Error(`La interfaz no alcanzó el estado esperado: ${contents()}`);
}
async function mount(user = team, selected = version) {
  serverUser = user;
  versions = [selected, nextVersion];
  root = createRoot(host);
  await act(async () => root!.render(<MemoryRouter initialEntries={[
    `/deliverables/${deliverable}?version=${selected.id}`,
  ]}><SessionProvider><Routes><Route path="/deliverables/:id" element={<Fixture />} /></Routes></SessionProvider></MemoryRouter>));
  await until(() => panel());
}
async function check(name: string, test: () => Promise<void>) {
  requests = [];
  intercept = undefined;
  try {
    await test();
    results.textContent += `\nOK ${name}`;
  } catch (error) {
    results.textContent += `\nFALLO ${name}: ${String(error)}`;
    throw error;
  } finally {
    await act(async () => { root?.unmount(); });
    root = undefined;
  }
}

const decisionPosts = () => requests.filter(r => r.options.method === 'POST' && r.url.pathname.endsWith('/decisions/'));
const decisionButton = (label: string) => [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent === label);
async function clickDecision(label: string) {
  const button = decisionButton(label);
  assert(button && !button.disabled, `Falta botón habilitado: ${label}`);
  await act(async () => button.click());
}
function decisionFrom(body: string): Decision {
  const { action, request_id } = JSON.parse(body);
  return { id: crypto.randomUUID(), version: version.id, actor: client.id, actor_name: client.name,
    action, request_id, created_at: version.created_at };
}
const ownKey = decisionAttemptKey(client.id, version.id);
async function run() {
  results.textContent = 'React DOM real; HTTP simulado; sin escrituras en backend.';
  await check('solo cliente en revisión puede decidir; los tres roles conservan decisión cerrada', async () => {
    for (const role of ['administrador', 'colaborador', 'cliente']) {
      for (const status of ['borrador', 'en_revision', 'cambios_solicitados', 'aprobada'] as const) {
        sessionStorage.removeItem(ownKey);
        const closed = ['cambios_solicitados', 'aprobada'].includes(status);
        const decision = closed ? decisionFrom(JSON.stringify({ action: 'aprobar', request_id: crypto.randomUUID() })) : null;
        await mount({ ...team, role }, { ...version, status, decision });
        assert(Boolean(decisionButton('Aprobar')) === (role === 'cliente' && status === 'en_revision'), 'Permiso incorrecto');
        if (closed) assert(host.querySelector('.selected-version [aria-label="Decisión registrada"]'), 'Falta decisión cerrada');
        await act(async () => root!.unmount()); root = undefined;
      }
    }
  });
  await check('respuesta perdida tras commit confirma por consulta y actualiza selección/historial', async () => {
    sessionStorage.removeItem(ownKey);
    let saved: Decision | null = null;
    intercept = ({ url, options }) => {
      if (options.method === 'POST' && url.pathname.endsWith('/decisions/')) {
        saved = decisionFrom(String(options.body));
        versions = [{ ...version, status: 'aprobada', decision: saved }, nextVersion];
        return Promise.reject(new TypeError('Respuesta perdida'));
      }
    };
    await mount(client); await clickDecision('Aprobar');
    await until(() => has('Decisión confirmada.'));
    assert(decisionPosts().length === 1 && saved, 'No se aceptó una única solicitud');
    assert(!sessionStorage.getItem(ownKey), 'El intento confirmado sigue pendiente');
    assert(!decisionButton('Aprobar'), 'Revisión cerrada conserva acción');
    await until(() => host.querySelectorAll('[aria-label="Decisión registrada"]').length === 2);
    const summaries = host.querySelectorAll('[aria-label="Decisión registrada"]');
    assert(summaries.length === 2, 'Selección e historial no reflejan la decisión');
    assert(!host.querySelector('.selected-version textarea'), 'Aprobada sigue permitiendo comentarios');
    const post = decisionPosts()[0];
    assert(new Headers(post.options.headers).get('X-CSRFToken') === 'csrf-fixture', 'Falta CSRF');
    assert(post.options.credentials === 'same-origin' && post.options.cache === 'no-store', 'Cambió sesión/caché');
  });
  await check('aprobación pasa a consulta y conserva comentarios, autoría, historial y descarga tras remontar', async () => {
    sessionStorage.removeItem(ownKey);
    let approved: DeliveryVersion | undefined;
    intercept = ({ url, options }) => {
      if (options.method === 'POST' && url.pathname.endsWith('/decisions/')) {
        approved = { ...version, status: 'aprobada', decision: decisionFrom(String(options.body)) };
        versions = [approved, nextVersion];
        return response(approved.decision, 201);
      }
    };
    const assertConsultation = async () => {
      await until(() => host.querySelectorAll('[aria-label="Decisión registrada"]').length === 2
        && has('Comentario previo visible'));
      const selected = host.querySelector('.selected-version')!;
      assert(selected.textContent?.includes('Aprobada'), 'No aparece aprobada');
      assert(selected.textContent?.includes(team.name), 'Se perdió la autoría');
      assert(selected.querySelector(`time[datetime="${version.created_at}"]`), 'Se perdió la fecha');
      assert(!selected.querySelector('textarea, form'), 'Aprobada conserva formulario de comentario');
      assert(!decisionButton('Aprobar') && !decisionButton('Solicitar cambios'), 'Aprobada conserva decisiones');
      const downloads = host.querySelectorAll<HTMLAnchorElement>(`a[href="${version.download_url}"]`);
      assert(downloads.length === 2, 'Selección/historial perdieron la descarga privada de V1');
      assert(!requests.some(r => r.options.method === 'POST' && r.url.pathname.endsWith('/comments/')),
        'La transición publicó un comentario');
    };
    await mount(client);
    await until(() => has('Comentario previo visible'));
    await clickDecision('Aprobar');
    await assertConsultation();
    assert(approved && decisionPosts().length === 1, 'No se confirmó una sola aprobación');
    await act(async () => root!.unmount()); root = undefined;
    await mount(client, approved);
    await assertConsultation();
    assert(decisionPosts().length === 1, 'Consultar aprobada volvió a decidir');
  });
  await check('intento incierto remonta, conserva clave/acción y reintenta el mismo contenido', async () => {
    sessionStorage.removeItem(ownKey);
    let succeed = false;
    intercept = ({ url, options }) => {
      if (options.method === 'POST' && url.pathname.endsWith('/decisions/')) {
        if (!succeed) return response({ detail: 'Servicio incierto' }, 503);
        const decision = decisionFrom(String(options.body));
        versions = [{ ...version, status: 'cambios_solicitados', decision }, nextVersion];
        return response(decision, 200);
      }
    };
    await mount(client); await clickDecision('Solicitar cambios');
    await until(() => has('Puedes reintentar el mismo intento.'));
    const firstBody = String(decisionPosts()[0].options.body);
    const original = readDecisionAttempt(client.id, version.id)!;
    assert(original.action === 'solicitar_cambios', 'Cambió acción');
    assert(!decisionButton('Aprobar'), 'Incierto permite elegir otra acción');
    await act(async () => root!.unmount()); root = undefined;
    await mount(client); await until(() => { const button = decisionButton('Reintentar el mismo intento'); return button && !button.disabled; });
    succeed = true; await clickDecision('Reintentar el mismo intento');
    await until(() => has('Decisión confirmada.'));
    assert(String(decisionPosts()[1].options.body) === firstBody, 'El reintento cambió contenido/clave');
    assert(!sessionStorage.getItem(ownKey), 'No se resolvió espera');
    await until(() => host.querySelectorAll('[aria-label="Decisión registrada"]').length === 2);
    assert(host.querySelectorAll('[aria-label="Decisión registrada"]').length === 2, 'Falta decisión en selección/historial');
  });
  await check('409 conserva mensaje definitivo aunque falle consulta; no hay otra clave ni envío', async () => {
    sessionStorage.removeItem(ownKey);
    let conflicted = false;
    intercept = ({ url, options }) => {
      if (options.method === 'POST' && url.pathname.endsWith('/decisions/')) {
        conflicted = true; return response({ detail: 'Conflicto' }, 409);
      }
      if (conflicted && url.pathname === `/api/versions/${version.id}/`) return Promise.reject(new TypeError('Consulta fallida'));
    };
    await mount(client); await clickDecision('Aprobar'); await until(() => has('Conflicto:'));
    assert(!sessionStorage.getItem(ownKey), '409 conserva espera');
    assert(!decisionButton('Aprobar') && !decisionButton('Reintentar el mismo intento'), '409 permite nuevo envío');
    assert(decisionPosts().length === 1, '409 se reintentó automáticamente');
  });
  await check('cambio de cuenta aborta POST; respuesta tardía no contamina ni borra intento anterior', async () => {
    sessionStorage.removeItem(ownKey);
    const late = deferred();
    intercept = ({ url, options }) => url.pathname.endsWith('/decisions/') && options.method === 'POST' ? late.promise : undefined;
    await mount(client); await clickDecision('Aprobar');
    const post = decisionPosts()[0];
    await act(async () => switchAccount(team)); await until(() => has('V1 seleccionada'));
    assert(post.options.signal?.aborted, 'No se abortó POST de cuenta anterior');
    await act(async () => late.resolve(response(decisionFrom(String(post.options.body)), 201)));
    await flush();
    assert(!has('Decisión confirmada.'), 'Respuesta tardía contaminó otra cuenta');
    assert(sessionStorage.getItem(ownKey), 'Se borró intento de cuenta anterior');
    sessionStorage.removeItem(ownKey);
  });
  await check('logout confirmado limpia solo intentos de su cuenta', async () => {
    sessionStorage.removeItem(ownKey);
    await mount(client);
    const attempt = { request_id: crypto.randomUUID(), action: 'aprobar' as const, state: 'uncertain' as const };
    writeDecisionAttempt(client.id, version.id, attempt);
    writeDecisionAttempt(team.id, version.id, attempt);
    await act(async () => logoutAccount());
    assert(!sessionStorage.getItem(ownKey), 'Logout conserva intentos propios');
    assert(readDecisionAttempt(team.id, version.id), 'Logout eliminó intentos de otra cuenta');
    sessionStorage.removeItem(decisionAttemptKey(team.id, version.id));
  });
  results.textContent += '\nTodas las comprobaciones pasaron.';
  document.documentElement.dataset.result = 'passed';
}
void run().catch(() => { document.documentElement.dataset.result = 'failed'; });
