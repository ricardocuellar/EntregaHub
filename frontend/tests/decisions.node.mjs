import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import vm from 'node:vm';
import { transformWithOxc } from 'vite';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

// Run: node --experimental-vm-modules --test tests/decisions.node.mjs
// Actual TSX/HTTP modules with controlled hooks, JSX and fetch.
// These checks cover handlers and cleanup, not React DOM or browser behavior.
let current;
let nextId = 0;
const hooks = {
  createContext() { return { Provider: 'Provider' }; },
  useContext() { return { user }; },
  useId() {
    const h = current, i = h.index++;
    return h.slots[i] ??= `fixture-${++nextId}`;
  },
  useState(initial) {
    const h = current, i = h.index++;
    if (!(i in h.slots)) h.slots[i] = typeof initial === 'function' ? initial() : initial;
    return [h.slots[i], value => {
      if (h.dead) h.lateWrites++;
      h.slots[i] = typeof value === 'function' ? value(h.slots[i]) : value;
    }];
  },
  useRef(initial) {
    const h = current, i = h.index++;
    return h.slots[i] ??= { current: initial };
  },
  useEffect(fn, deps) {
    const h = current, i = h.index++, previous = h.slots[i];
    if (!previous || deps.some((x, j) => x !== previous.deps[j])) {
      h.effects.push(() => { previous?.cleanup?.(); h.slots[i] = { deps, cleanup: fn() }; });
    }
  },
  useCallback(fn, deps) {
    const h = current, i = h.index++, previous = h.slots[i];
    if (!previous || deps.some((x, j) => x !== previous.deps[j])) h.slots[i] = { deps, fn };
    return h.slots[i].fn;
  },
};
function harness(Component, props) {
  return {
    slots: [], index: 0, effects: [], lateWrites: 0, dead: false,
    render() {
      current = this; this.index = 0;
      this.tree = Component(props); current = null;
      for (const effect of this.effects.splice(0)) effect();
      return this.tree;
    },
    unmount() { this.dead = true; for (const slot of this.slots) slot?.cleanup?.(); },
  };
}
const jsx = (type, props, key) => ({ type, props: props ?? {}, key });
let user = { id: 'd9577344-a08e-4a80-b799-57581044fdd7', role: 'colaborador' };
let params = { id: 'c543a52e-650a-4b8d-ac6d-81f93a3eed91' };
let search = new URLSearchParams();
let handler;
const calls = [];
const storage = new Map();
const sessionStorage = {
  get length() { return storage.size; },
  key: index => [...storage.keys()][index] ?? null,
  getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
  removeItem: key => storage.delete(key),
};
let uuidCalls = 0;
const context = vm.createContext({
  sessionStorage, crypto: { randomUUID() { uuidCalls++; return randomUUID(); } },
  URL, Headers, FormData, File, AbortController, console,
  window: { location: { origin: 'http://localhost:5174' } },
  document: { activeElement: null, body: {} },
  fetch: async (url, options) => { calls.push({ url: String(url), options }); return handler(String(url), options); },
});
const modules = new Map();
function synthetic(key, values) {
  const module = new vm.SyntheticModule(Object.keys(values), function () {
    for (const [name, value] of Object.entries(values)) this.setExport(name, value);
  }, { context, identifier: key });
  modules.set(key, module);
  return module;
}
synthetic('react', hooks);
synthetic('react/jsx-runtime', { jsx, jsxs: jsx, Fragment: 'fragment' });
synthetic('react-router-dom', {
  Link: 'Link', useParams: () => params, useSearchParams: () => [search],
});
const root = fileURLToPath(new URL('../src/', import.meta.url));
synthetic(path.join(root, 'session/SessionProvider.tsx'), { useSession: () => ({ user }) });
async function load(filename) {
  if (modules.has(filename)) return modules.get(filename);
  const source = await fs.readFile(filename, 'utf8');
  const { code } = await transformWithOxc(source, filename, { jsx: { runtime: 'automatic' } });
  const module = new vm.SourceTextModule(code, { context, identifier: filename });
  modules.set(filename, module);
  await module.link(async (specifier, parent) => {
    if (modules.has(specifier)) return modules.get(specifier);
    let resolved = path.resolve(path.dirname(parent.identifier), specifier);
    for (const ext of ['', '.ts', '.tsx']) {
      try { if ((await fs.stat(resolved + ext)).isFile()) return load(resolved + ext); } catch {}
    }
    throw new Error(`Unknown import ${specifier}`);
  });
  return module;
}
async function namespace(name) {
  const module = await load(path.join(root, name));
  if (module.status !== 'evaluated') await module.evaluate();
  return module.namespace;
}
const { DecisionPanel, DecisionSummary } = await namespace('features/deliveries/DecisionPanel.tsx');
const attempts = await namespace('features/deliveries/decisionAttempt.ts');
const { VersionHistory } = await namespace('features/deliveries/VersionHistory.tsx');
const { CommentsPanel } = await namespace('features/deliveries/CommentsPanel.tsx');
const version = {
  id: '5100e1c3-ac7f-415d-a42a-859b711247d6', deliverable: 'c543a52e-650a-4b8d-ac6d-81f93a3eed91', number: 1,
  author: user.id, author_name: 'Fixture', created_at: '2026-12-09T10:00:00Z', status: 'en_revision',
  decision: null, download_url: '/api/versions/5100e1c3-ac7f-415d-a42a-859b711247d6/download/',
};
const client = { ...user, role: 'cliente' };
const response = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const tick = async () => { for (let i = 0; i < 25; i++) await Promise.resolve(); };
function nodes(tree) {
  if (Array.isArray(tree)) return tree.flatMap(nodes);
  if (!tree || typeof tree !== 'object') return [];
  return [tree, ...nodes(tree.props?.children)];
}
function text(tree) {
  if (Array.isArray(tree)) return tree.map(text).join(' ');
  if (!tree || typeof tree === 'boolean') return '';
  return typeof tree === 'object' ? text(tree.props?.children) : String(tree);
}
const button = (h, label) => { h.render(); return nodes(h.tree).find(n => n.type === 'button' && text(n) === label); };
const click = async (h, label) => { button(h, label).props.onClick(); await tick(); };
const posts = () => calls.filter(c => c.options.method === 'POST');
const stored = (account = client.id, id = version.id) => attempts.readDecisionAttempt(account, id);
let updates;
function panel(extra = {}) {
  return harness(DecisionPanel, { version, user: client, onUpdated: row => updates.push(row), ...extra });
}
function setup() {
  calls.length = 0; storage.clear(); uuidCalls = 0; updates = [];
  handler = async url => url.endsWith('/csrf/') ? response({ csrfToken: 'fixture-csrf' }) : response(version);
}
function accepted(body, actor = client.id) {
  return { id: randomUUID(), version: version.id, actor, actor_name: 'Cliente fixture',
    action: body.action, request_id: body.request_id, created_at: version.created_at };
}

test('solo cliente en revisión ofrece Aprobar/Solicitar cambios, sin motivos', () => {
  setup();
  for (const role of ['administrador', 'colaborador', 'cliente']) {
    for (const status of ['borrador', 'en_revision', 'cambios_solicitados', 'aprobada']) {
      const h = panel({ user: { ...client, role }, version: { ...version, status } });
      assert.equal(Boolean(button(h, 'Aprobar')), role === 'cliente' && status === 'en_revision');
      assert.equal(Boolean(button(h, 'Solicitar cambios')), role === 'cliente' && status === 'en_revision');
      assert.equal(nodes(h.tree).some(n => n.type === 'textarea'), false);
      h.unmount();
    }
  }
});

test('aceptación y doble clic usan un UUID y solo action/request_id, con CSRF/sesión/no-store', async () => {
  setup();
  const late = deferred();
  handler = async (url, options) => url.endsWith('/csrf/') ? response({ csrfToken: 'fixture-csrf' })
    : options.method === 'POST' ? late.promise : response(version);
  const h = panel();
  const approve = button(h, 'Aprobar');
  approve.props.onClick(); approve.props.onClick(); await tick();
  assert.equal(posts().length, 1); assert.equal(uuidCalls, 1);
  const post = posts()[0], body = JSON.parse(post.options.body);
  assert.equal(body.request_id, stored().request_id);
  assert.deepEqual(Object.keys(body).sort(), ['action', 'request_id']);
  assert.equal(post.options.headers.get('X-CSRFToken'), 'fixture-csrf');
  assert.equal(post.options.credentials, 'same-origin'); assert.equal(post.options.cache, 'no-store');
  assert.deepEqual(Object.keys(stored()).sort(), ['action', 'request_id', 'state']);
  assert.equal(stored().state, 'sending');
  late.resolve(response(accepted(body), 201)); await tick();
  assert.equal(stored(), null); assert.equal(updates[0].status, 'aprobada');
  assert.match(text(h.render()), /Decisión confirmada/);
  assert.equal(button(h, 'Aprobar'), undefined);
  h.unmount();
});

test('respuesta perdida tras commit consulta decisión y confirma sin repetir POST', async () => {
  setup();
  let saved;
  handler = async (url, options) => {
    if (url.endsWith('/csrf/')) return response({ csrfToken: 'fixture-csrf' });
    if (options.method === 'POST') { saved = accepted(JSON.parse(options.body)); throw new TypeError('Red perdida'); }
    return response({ ...version, status: 'aprobada', decision: saved });
  };
  const h = panel(); await click(h, 'Aprobar');
  assert.equal(posts().length, 1); assert.equal(uuidCalls, 1);
  assert.equal(stored(), null); assert.equal(updates[0].decision.id, saved.id);
  assert.match(text(h.render()), /Decisión confirmada/); h.unmount();
});

test('fallo incierto persiste acción/clave y reintenta el mismo contenido tras remontar', async () => {
  setup();
  handler = async (url, options) => options.method === 'POST' ? response({ detail: 'Incierto' }, 503) : response(version);
  const first = panel(); await click(first, 'Solicitar cambios');
  const body = posts()[0].options.body, key = stored().request_id;
  assert.equal(stored().state, 'uncertain');
  assert.equal(button(first, 'Aprobar'), undefined);
  first.unmount();
  const restored = panel(); restored.render(); await tick();
  assert.equal(stored().request_id, key);
  assert.equal(button(restored, 'Solicitar cambios'), undefined);
  handler = async (url, options) => options.method === 'POST'
    ? response(accepted(JSON.parse(options.body)), 200) : response(version);
  await click(restored, 'Reintentar el mismo intento');
  assert.equal(posts().length, 2); assert.equal(posts()[1].options.body, body);
  assert.equal(uuidCalls, 1); assert.equal(stored(), null);
  assert.equal(updates[0].status, 'cambios_solicitados'); restored.unmount();
});

test('timeout conserva identidad en storage; recargar y consultar reconoce exactamente su Decision', async () => {
  setup();
  let saved;
  let readable = false;
  handler = async (url, options) => {
    if (options.method === 'POST') {
      saved = accepted(JSON.parse(options.body));
      const error = new Error('Timeout de transporte'); error.name = 'TimeoutError'; throw error;
    }
    if (!readable) throw new TypeError('Consulta temporalmente inaccesible');
    return response({ ...version, status: 'aprobada', decision: saved });
  };
  const first = panel(); await click(first, 'Aprobar');
  const body = JSON.parse(posts()[0].options.body);
  const key = attempts.decisionAttemptKey(client.id, version.id);
  assert.deepEqual(JSON.parse(storage.get(key)), { ...body, state: 'uncertain' });
  assert.equal(stored(randomUUID()), null); assert.equal(stored(client.id, randomUUID()), null);
  first.unmount();
  const reloaded = panel(); reloaded.render(); await tick();
  assert.equal(stored().request_id, body.request_id);
  assert.equal(stored().action, body.action);
  readable = true;
  await click(reloaded, 'Consultar resultado');
  assert.equal(updates[0].decision.id, saved.id);
  assert.equal(stored(), null); assert.equal(posts().length, 1); assert.equal(uuidCalls, 1);
  assert.match(text(reloaded.render()), /Decisión confirmada/); reloaded.unmount();
});

test('reconocer Decision exige actor, versión, acción y clave coincidentes', () => {
  setup();
  const attempt = { request_id: randomUUID(), action: 'aprobar', state: 'uncertain' };
  const decision = accepted(attempt);
  assert.equal(attempts.matchesDecision(decision, client.id, version.id, attempt), true);
  for (const changed of [{ actor: randomUUID() }, { version: randomUUID() },
    { action: 'solicitar_cambios' }, { request_id: randomUUID() }]) {
    assert.equal(attempts.matchesDecision({ ...decision, ...changed }, client.id, version.id, attempt), false);
  }
});

test('consulta fallida y 409 resuelven espera sin generar otra clave ni reenviar', async () => {
  setup();
  handler = async (url, options) => {
    if (options.method === 'POST') return response({ detail: 'Conflicto' }, 409);
    throw new TypeError('Consulta fallida');
  };
  const h = panel(); await click(h, 'Aprobar');
  assert.equal(stored(), null); assert.equal(posts().length, 1); assert.equal(uuidCalls, 1);
  assert.equal(button(h, 'Aprobar'), undefined);
  assert.equal(button(h, 'Reintentar el mismo intento'), undefined);
  assert.match(text(h.tree), /Conflicto/); h.unmount();
});

test('remontar con decisión de otro actor no confirma usando solo request_id', async () => {
  setup();
  const attempt = { request_id: randomUUID(), action: 'aprobar', state: 'sending' };
  attempts.writeDecisionAttempt(client.id, version.id, attempt);
  handler = async () => response({ ...version, status: 'aprobada', decision: accepted(attempt, randomUUID()) });
  const h = panel(); h.render(); await tick();
  assert.doesNotMatch(text(h.render()), /Decisión confirmada/);
  assert.match(text(h.tree), /otra decisión/);
  assert.equal(stored(), null); assert.equal(posts().length, 0); assert.equal(uuidCalls, 0); h.unmount();
});

test('abortos conservan intento y respuestas tardías no escriben en otra cuenta/versión', async () => {
  setup();
  const late = deferred(); handler = async () => late.promise;
  const old = panel(); await click(old, 'Aprobar');
  const post = posts()[0]; old.unmount();
  assert.equal(post.options.signal.aborted, true);
  const next = panel({ user: { ...client, id: randomUUID() }, version: { ...version, id: randomUUID() } });
  next.render();
  late.resolve(response(accepted(JSON.parse(post.options.body)), 201)); await tick();
  assert.equal(old.lateWrites, 0); assert.equal(updates.length, 0);
  assert.ok(stored()); assert.equal(button(next, 'Aprobar')?.props.disabled, false);
  next.unmount();
});

test('sessionStorage inaccesible impide enviar sin clave persistida; no afecta otras claves', async () => {
  setup(); storage.set('ajeno', 'conservar');
  const setItem = sessionStorage.setItem;
  sessionStorage.setItem = () => { throw new Error('Sin espacio'); };
  try {
    const h = panel(); await click(h, 'Aprobar');
    assert.equal(posts().length, 0); assert.match(text(h.render()), /No se envió/); h.unmount();
  } finally { sessionStorage.setItem = setItem; }
  assert.equal(storage.get('ajeno'), 'conservar');
});

test('SelectedVersion actualiza estado/historial y conserva decisión cerrada si falla recarga', async () => {
  setup(); user = client; search = new URLSearchParams(`version=${version.id}`);
  handler = async url => response(url.includes('/deliverables/')
    ? { count: 1, results: [version], next: null, previous: null } : version);
  let refreshes = 0;
  const history = harness(VersionHistory, { deliverable: version.deliverable, page: 1, refresh: 0,
    href: () => '/fixture', onSubmitted: () => refreshes++ });
  history.render();
  const node = nodes(history.tree).find(n => typeof n.type === 'function' && n.props.id === version.id);
  const selected = harness(node.type, node.props); selected.render(); await tick(); selected.render();
  const panelNode = nodes(selected.tree).find(n => n.type === DecisionPanel);
  const decision = accepted({ request_id: randomUUID(), action: 'aprobar' });
  panelNode.props.onUpdated({ ...version, status: 'aprobada', decision });
  assert.equal(refreshes, 1);
  node.props.refresh++;
  handler = async () => { throw new TypeError('Error de recarga'); };
  selected.render(); await tick(); selected.render();
  const metadata = nodes(selected.tree).find(n => n.type?.name === 'VersionMetadata');
  const summary = nodes(metadata.type(metadata.props)).find(n => n.type === DecisionSummary);
  assert.equal(summary.props.version.decision.id, decision.id);
  assert.equal(summary.props.version.status, 'aprobada');
  handler = async () => response({ detail: 'Acceso revocado' }, 403);
  node.props.refresh++; selected.render(); await tick(); selected.render();
  assert.equal(nodes(selected.tree).some(n => n.type?.name === 'VersionMetadata'), false);
  selected.unmount(); history.unmount(); search = new URLSearchParams();
});

test('aprobar deja consulta con comentarios previos y descarga en selección e historial', async () => {
  setup(); user = client; search = new URLSearchParams(`version=${version.id}`);
  const page = rows => ({ count: rows.length, results: rows, next: null, previous: null });
  let currentVersion = version;
  const previous = { id: randomUUID(), version: version.id, author: client.id,
    author_name: 'Cliente fixture', created_at: version.created_at,
    text: 'Comentario previo visible', is_internal: false };
  handler = async (url, options) => {
    const pathname = new URL(url).pathname;
    if (pathname.endsWith('/csrf/')) return response({ csrfToken: 'fixture-csrf' });
    if (pathname.endsWith('/decisions/') && options.method === 'POST') {
      const decision = accepted(JSON.parse(options.body));
      currentVersion = { ...version, status: 'aprobada', decision };
      return response(decision, 201);
    }
    if (pathname.endsWith('/comments/')) return response(page([previous]));
    return response(url.includes('/deliverables/') ? page([currentVersion]) : currentVersion);
  };
  const props = { deliverable: version.deliverable, page: 1, refresh: 0,
    href: () => '/fixture', onSubmitted: () => { props.refresh++; } };
  const history = harness(VersionHistory, props);
  history.render(); await tick(); history.render();
  const selectedNode = nodes(history.tree).find(n => typeof n.type === 'function' && n.props.id === version.id);
  const selected = harness(selectedNode.type, selectedNode.props);
  selected.render(); await tick(); selected.render();
  const commentNode = nodes(selected.tree).find(n => n.type === CommentsPanel);
  const comments = harness(CommentsPanel, commentNode.props);
  comments.render();
  const listNode = nodes(comments.tree).find(n => typeof n.type === 'function' && n.props.version === version.id);
  const list = harness(listNode.type, listNode.props);
  list.render(); await tick();
  assert.match(text(list.render()), /Comentario previo visible/);
  const decisionNode = nodes(selected.tree).find(n => n.type === DecisionPanel);
  const decisionPanel = harness(DecisionPanel, decisionNode.props);
  await click(decisionPanel, 'Aprobar');
  assert.equal(currentVersion.status, 'aprobada');
  selected.render();
  const closedComments = nodes(selected.tree).find(n => n.type === CommentsPanel);
  assert.equal(closedComments.key, commentNode.key);
  commentNode.props.version = closedComments.props.version;
  assert.equal(nodes(comments.render()).some(n => n.type === 'form'), false);
  assert.match(text(list.render()), /Comentario previo visible/);
  assert.equal(button(decisionPanel, 'Aprobar'), undefined);
  history.render(); await tick(); history.render();
  for (const tree of [selected.tree, history.tree]) {
    const metadata = nodes(tree).find(n => n.type?.name === 'VersionMetadata');
    assert.equal(metadata.props.version.id, version.id);
    assert.equal(metadata.props.version.author, version.author);
    assert.equal(metadata.props.version.created_at, version.created_at);
    assert.equal(metadata.props.version.decision.id, currentVersion.decision.id);
    const rendered = nodes(metadata.type(metadata.props));
    assert.equal(rendered.find(n => n.type === 'a').props.href, version.download_url);
    assert.equal(rendered.find(n => n.type === DecisionSummary).props.version.status, 'aprobada');
  }
  const reloaded = harness(selectedNode.type, { ...selectedNode.props, refresh: props.refresh });
  reloaded.render(); await tick(); reloaded.render();
  const reloadedComments = nodes(reloaded.tree).find(n => n.type === CommentsPanel);
  assert.equal(reloadedComments.props.version.status, 'aprobada');
  assert.equal(posts().length, 1);
  assert.ok(calls.every(c => c.options.credentials === 'same-origin' && c.options.cache === 'no-store'));
  for (const h of [reloaded, decisionPanel, list, comments, selected, history]) h.unmount();
  search = new URLSearchParams();
});

// Load the real provider after the history module's controlled session import.
const providerPath = path.join(root, 'session/SessionProvider.tsx');
const controlledSessionModule = modules.get(providerPath);
modules.delete(providerPath);
const { SessionProvider } = await namespace('session/SessionProvider.tsx');
modules.set(providerPath, controlledSessionModule);
test('logout confirmado limpia solo intentos de su cuenta; fallo conserva todas las claves', async () => {
  setup();
  const attempt = { request_id: randomUUID(), action: 'aprobar', state: 'uncertain' };
  const other = randomUUID();
  attempts.writeDecisionAttempt(client.id, version.id, attempt);
  attempts.writeDecisionAttempt(client.id, randomUUID(), attempt);
  attempts.writeDecisionAttempt(other, version.id, attempt);
  storage.set('ajeno', 'conservar');
  let fail = true;
  handler = async (url, options) => {
    if (url.endsWith('/me/')) return response({ user: client });
    if (url.endsWith('/logout/')) return response({ detail: 'Logout' }, fail ? 503 : 200);
    return response({ csrfToken: 'fixture-csrf' });
  };
  const h = harness(SessionProvider, { children: null }); h.render(); await tick();
  await assert.rejects(h.render().props.value.logout());
  assert.ok(stored()); assert.equal(h.render().props.value.user.id, client.id);
  fail = false; await h.render().props.value.logout();
  assert.equal(stored(), null); assert.ok(stored(other));
  assert.equal(storage.size, 2); assert.equal(storage.get('ajeno'), 'conservar');
  assert.equal(h.render().props.value.user, null); h.unmount();
});
