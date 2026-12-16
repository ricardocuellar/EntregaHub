import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { CommentsPanel } from '../src/features/deliveries/CommentsPanel';
import { DeliverableArea } from '../src/features/deliveries/DeliverableArea';
import type { Comment, DeliveryVersion } from '../src/features/deliveries/types';
import { SessionProvider, useSession } from '../src/session/SessionProvider';

// Open /tests/comment-access.html in the current Vite server. Real React DOM,
// routing, session, HTTP client and aborts; only fetch is replaced, before mount.
// No backend request, normal-data mutation, dependency or decision API required.
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.querySelector<HTMLDivElement>('#fixture')!;
const results = document.querySelector<HTMLPreElement>('#results')!;
const deliverable = '00000000-0000-4000-8000-000000000010';
const team = { id: '00000000-0000-4000-8000-000000000001', username: 'equipo.fixture', name: 'Equipo', role: 'colaborador' };
const client = { id: '00000000-0000-4000-8000-000000000002', username: 'cliente.fixture', name: 'Cliente', role: 'cliente' };
const version: DeliveryVersion = {
  id: '00000000-0000-4000-8000-000000000020', deliverable, number: 1,
  author: team.id, author_name: team.name, created_at: '2026-12-01T10:00:00Z', status: 'en_revision',
  comments_locked: false,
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
  selectVersion = (id, targetDeliverable = deliverable) => navigate(`/deliverables/${targetDeliverable}?version=${id}`);
  return session.user ? <DeliverableArea /> : <p>Comprobando sesión de fixture…</p>;
}
function assert(value: unknown, message: string): asserts value {
  if (!value) throw Error(message);
}
const contents = () => host.textContent ?? '';
const panel = () => host.querySelector<HTMLElement>('[aria-label="Comentarios de la versión"]');
const textarea = () => panel()?.querySelector<HTMLTextAreaElement>('textarea');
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
async function type(text: string) {
  const field = textarea();
  assert(field, 'Falta el formulario permitido');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, text);
    field.dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function submit() {
  const form = panel()?.querySelector('form');
  assert(form, 'Falta el formulario para publicar');
  await act(async () => { form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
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

async function run() {
  results.textContent = 'React DOM real; respuestas HTTP de fixtures.';
  await check('aprobada oculta formulario y conserva comentarios para los tres roles', async () => {
    for (const role of ['administrador', 'colaborador', 'cliente']) {
      await mount({ ...team, role }, { ...version, status: 'aprobada' });
      await until(() => has('Comentario previo visible'));
      assert(!panel()?.querySelector('form'), 'Aprobada muestra formulario');
      await act(async () => root!.unmount()); root = undefined;
    }
  });
  await check('positivos: formulario según rol/estado; POST con sesión, CSRF y sin caché', async () => {
    for (const role of ['administrador', 'colaborador', 'cliente']) {
      for (const status of ['borrador', 'en_revision', 'cambios_solicitados'] as const) {
        await mount({ ...team, role }, { ...version, status });
        const allowed = role !== 'cliente' || status !== 'borrador';
        assert(Boolean(textarea()) === allowed, `Formulario incorrecto: ${role}/${status}`);
        if (allowed) {
          await type('  Texto legítimo de prueba  '); await submit();
          await until(() => has('Comentario publicado.'));
          const post = [...requests].reverse().find(r => r.options.method === 'POST' && r.url.pathname.endsWith('/comments/'))!;
          assert(JSON.stringify(JSON.parse(String(post.options.body))) === JSON.stringify({ text: 'Texto legítimo de prueba' }), 'POST contiene campos ajenos al texto');
          assert(new Headers(post.options.headers).get('X-CSRFToken') === 'csrf-fixture', 'Falta CSRF');
          assert(post.options.credentials === 'same-origin' && post.options.cache === 'no-store', 'Sesión/caché incorrectas');
        }
        await act(async () => root!.unmount()); root = undefined;
      }
    }
  });
  await check('cambiar a aprobada con texto pendiente oculta formulario, conserva comentarios', async () => {
    versions = [version];
    root = createRoot(host);
    await act(async () => root!.render(<CommentsPanel version={version} role="colaborador" />));
    await until(() => has('Comentario previo visible'));
    await type('Borrador sin publicar');
    await act(async () => root!.render(<CommentsPanel version={{ ...version, status: 'aprobada' }} role="colaborador" />));
    assert(!panel()?.querySelector('form'), 'Aprobada conserva un formulario con el texto pendiente');
    assert(has('Comentario previo visible'), 'Se ocultaron los comentarios anteriores');
  });
  await check('dos V1 de entregables distintos conservan sus comentarios al seleccionar y volver', async () => {
    const otherDeliverable = '00000000-0000-4000-8000-000000000011';
    const otherVersion = { ...nextVersion, deliverable: otherDeliverable, number: 1 };
    assert(version.number === otherVersion.number && version.id !== otherVersion.id, 'La fixture debe tener dos V1 distintas');
    const firstText = 'Comentario exclusivo de primera V1';
    const secondText = 'Comentario exclusivo de segunda V1';
    const savedText = 'Publicado únicamente en segunda V1';
    const ownComments = new Map([
      [version.id, [comment(version, firstText)]],
      [otherVersion.id, [{ ...comment(otherVersion, secondText), id: '00000000-0000-4000-8000-000000000031' }]],
    ]);
    intercept = ({ url, options }) => {
      if (url.pathname === `/api/deliverables/${otherDeliverable}/`) return response({
        id: otherDeliverable, project: '00000000-0000-4000-8000-000000000040', title: 'Segunda entrega',
        description: '', target_date: '2026-12-12', created_by: team.id, created_at: version.created_at,
      });
      for (const selected of [version, otherVersion]) {
        if (url.pathname === `/api/deliverables/${selected.deliverable}/versions/`) return response(page([selected]));
        if (url.pathname === `/api/versions/${selected.id}/`) return response(selected);
        if (url.pathname === `/api/versions/${selected.id}/comments/`) {
          const rows = ownComments.get(selected.id)!;
          if (options.method === 'POST') {
            const saved = { ...comment(selected, JSON.parse(String(options.body)).text),
              id: '00000000-0000-4000-8000-000000000032' };
            rows.push(saved);
            return response(saved, 201);
          }
          return response(page(rows));
        }
      }
    };
    await mount(client);
    await until(() => has(firstText));
    assert(!has(secondText), 'Primera V1 muestra comentarios de la segunda');
    await type('Texto pendiente de primera V1');
    await act(async () => selectVersion(otherVersion.id, otherDeliverable));
    await until(() => has(secondText));
    assert(has('V1 seleccionada') && !has(firstText), 'La segunda V1 heredó comentarios por número');
    assert(textarea()?.value === '', 'La segunda V1 heredó texto pendiente');
    await type(savedText); await submit();
    await until(() => has(savedText));
    const post = requests.filter(r => r.options.method === 'POST' && r.url.pathname.endsWith('/comments/'));
    assert(post.length === 1 && post[0].url.pathname === `/api/versions/${otherVersion.id}/comments/`, 'La publicación no usó el UUID seleccionado');
    await act(async () => selectVersion(version.id));
    await until(() => has(firstText));
    assert(!has(secondText) && !has(savedText), 'Volver a primera V1 mezcló comentarios');
    await act(async () => selectVersion(otherVersion.id, otherDeliverable));
    await until(() => has(secondText) && has(savedText));
    assert(!has(firstText), 'Recargar segunda V1 mezcló comentarios');
    assert(ownComments.get(version.id)!.length === 1 && ownComments.get(otherVersion.id)!.length === 2,
      'La publicación reasignó o duplicó comentarios entre versiones');
    assert(requests.filter(r => r.url.pathname.endsWith('/comments/')).every(r =>
      r.options.credentials === 'same-origin' && r.options.cache === 'no-store'), 'Se perdió sesión o política sin caché');
  });
  for (const target of ['versión', 'cuenta'] as const) {
    for (const outcome of ['éxito', 'error'] as const) {
      await check(`cambio de ${target} descarta texto, listado y POST tardíos (${outcome})`, async () => {
        const lateRead = deferred(), latePost = deferred();
        const oldAccount = team.id;
        intercept = ({ url, options }) => {
          if (url.pathname === `/api/versions/${version.id}/comments/` && serverUser.id === oldAccount) {
            return options.method === 'POST' ? latePost.promise : lateRead.promise;
          }
          if (url.pathname.endsWith('/comments/')) return response(page([comment(nextVersion, 'Comentario de la selección actual')]));
        };
        await mount();
        await type('Texto de cuenta/versión anterior'); await submit();
        const oldRequests = requests.filter(r => r.url.pathname.endsWith('/comments/'));
        assert(oldRequests.length === 2, 'No se iniciaron lectura y publicación pendientes');
        await act(async () => { if (target === 'versión') selectVersion(nextVersion.id); else await switchAccount(client); });
        await until(() => has('Comentario de la selección actual'));
        assert(textarea()?.value === '', 'Se conservó texto anterior');
        assert(oldRequests.every(r => r.options.signal?.aborted), 'No se abortaron lectura/publicación anteriores');
        await act(async () => {
          lateRead.resolve(response(page([comment(version, 'RESULTADO ANTIGUO PRIVADO')])));
          if (outcome === 'éxito') latePost.resolve(response(comment(version, 'POST ANTIGUO'), 201));
          else latePost.reject(new TypeError('ERROR ANTIGUO'));
        });
        await flush();
        assert(!has('ANTIGUO') && !has('Comentario publicado.') && !has('No se pudo confirmar'), 'Una respuesta tardía contaminó la selección actual');
        assert(textarea()?.value === '', 'Una respuesta tardía alteró el formulario actual');
      });
    }
  }
  await check('detalle de versión tardío se descarta tras cambiar la selección', async () => {
    const late = deferred();
    intercept = ({ url }) => url.pathname === `/api/versions/${version.id}/` ? late.promise : undefined;
    serverUser = team; versions = [version, nextVersion];
    root = createRoot(host);
    await act(async () => root!.render(<MemoryRouter initialEntries={[`/deliverables/${deliverable}?version=${version.id}`]}>
      <SessionProvider><Routes><Route path="/deliverables/:id" element={<Fixture />} /></Routes></SessionProvider>
    </MemoryRouter>));
    await until(() => has('Cargando versión seleccionada'));
    const old = requests.find(r => r.url.pathname === `/api/versions/${version.id}/`)!;
    await act(async () => selectVersion(nextVersion.id));
    await until(() => has('V2 seleccionada'));
    assert(old.options.signal?.aborted, 'No se abortó el detalle anterior');
    await act(async () => late.resolve(response({ ...version, author_name: 'DETALLE ANTIGUO' })));
    await flush();
    assert(!has('DETALLE ANTIGUO') && has('V2 seleccionada'), 'Se mostró el detalle tardío anterior');
  });
  results.textContent += '\nTodas las comprobaciones pasaron.';
  document.documentElement.dataset.result = 'passed';
}
void run().catch(() => { document.documentElement.dataset.result = 'failed'; });
