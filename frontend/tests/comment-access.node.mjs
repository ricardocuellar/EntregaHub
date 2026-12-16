import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import vm from 'node:vm';
import { transformWithOxc } from 'vite';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

// Run: node --experimental-vm-modules --test tests/comment-access.node.mjs
// Actual TSX/HTTP modules with controlled hooks, JSX and fetch.
// These checks cover handlers and cleanup, not React DOM or browser behavior.
let current;
let nextId = 0;
const hooks = {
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
const context = vm.createContext({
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
const api = await namespace('features/deliveries/api.ts');
const { CommentsPanel } = await namespace('features/deliveries/CommentsPanel.tsx');
const { DeliverableArea } = await namespace('features/deliveries/DeliverableArea.tsx');
const { VersionHistory } = await namespace('features/deliveries/VersionHistory.tsx');
const { Dashboard } = await namespace('features/dashboard/Dashboard.tsx');
const { Pagination } = await namespace('features/deliveries/historyUi.tsx');
const project = '8acf59ea-0b78-4ea2-a1dd-e382b90736c1';
const deliverable = params.id;
const row = {
  id: deliverable, project, title: 'Entrega', description: '', target_date: '2026-12-10',
  created_by: user.id, created_at: '2026-12-09T10:00:00Z',
};
const version = {
  id: '5100e1c3-ac7f-415d-a42a-859b711247d6', deliverable, number: 1,
  author: user.id, author_name: 'Prueba', created_at: row.created_at, status: 'en_revision',
  comments_locked: false,
  download_url: '/api/versions/5100e1c3-ac7f-415d-a42a-859b711247d6/download/',
};
const response = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
const page = rows => ({ count: rows.length, results: rows, next: null, previous: null });
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const tick = async () => { for (let i = 0; i < 15; i++) await Promise.resolve(); };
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
const find = (h, predicate) => { h.render(); return nodes(h.tree).find(predicate); };
const form = h => find(h, n => n.type === 'form');
const button = (h, label) => find(h, n => n.type === 'button' && text(n).includes(label));
const submit = h => form(h).props.onSubmit({ preventDefault() {}, currentTarget: { contains: () => false } });

const saved = { id: 'comentario-fixture', version: version.id, text: 'Legítimo', is_internal: false };
const fill = (h, value) => find(h, n => n.type === 'textarea').props.onChange({ target: { value } });
const listNode = h => find(h, n => typeof n.type === 'function' && n.props.version === version.id);

function setup() {
  calls.length = 0;
  handler = async (url, options) => url.endsWith('/csrf/')
    ? response({ csrfToken: 'token-test' })
    : options.method === 'POST' ? response(saved, 201) : response(page([saved]));
}

test('matriz de formulario por tres roles y cuatro estados, con positivos', () => {
  setup();
  let allowedCount = 0;
  for (const role of ['administrador', 'colaborador', 'cliente']) {
    for (const status of ['borrador', 'en_revision', 'cambios_solicitados', 'aprobada']) {
      const allowed = status !== 'aprobada' && (status !== 'borrador' || role !== 'cliente');
      const h = harness(CommentsPanel, { version: { ...version, status }, role });
      assert.equal(Boolean(form(h)), allowed, `${role}/${status}`);
      assert.ok(listNode(h), 'El listado debe permanecer montado');
      if (allowed) allowedCount++;
      h.unmount();
    }
  }
  assert.equal(allowedCount, 8);
});

test('POST legítimo recorta texto y usa únicamente text, sesión, CSRF y no-store', async () => {
  setup();
  const h = harness(CommentsPanel, { version, role: 'cliente' });
  fill(h, '  Legítimo\n');
  await submit(h);
  const post = calls.find(c => c.options.method === 'POST');
  assert.equal(post.url, `http://localhost:5174/api/versions/${version.id}/comments/`);
  assert.deepEqual(JSON.parse(post.options.body), { text: 'Legítimo' });
  assert.equal(post.options.headers.get('X-CSRFToken'), 'token-test');
  assert.equal(post.options.credentials, 'same-origin');
  assert.equal(post.options.cache, 'no-store');
  assert.equal(find(h, n => n.type === 'textarea').props.value, '');
  assert.match(text(h.tree), /Comentario publicado/);
  h.unmount();
});

test('comments_locked cierra versiones anteriores para todos los roles y conserva conversación', async () => {
  setup();
  for (const role of ['administrador', 'colaborador', 'cliente']) {
    const props = { version: { ...version, status: 'cambios_solicitados' }, role };
    const h = harness(CommentsPanel, props);
    fill(h, 'Pendiente sin publicar');
    const node = listNode(h);
    const list = harness(node.type, node.props);
    list.render(); await tick();
    assert.match(text(list.render()), /Legítimo/);
    props.version = { ...props.version, comments_locked: true };
    assert.equal(form(h), undefined);
    assert.equal(listNode(h).type, node.type);
    assert.equal(listNode(h).key, node.key);
    assert.match(text(h.tree), /posterior del mismo entregable fue aprobada/);
    assert.match(text(h.tree), /La conversación se conserva/);
    assert.match(text(list.render()), /Legítimo/);
    list.unmount(); h.unmount();

    // V3 receives its own server flag, independent of V2's approval.
    for (const status of ['borrador', 'en_revision']) {
      const later = harness(CommentsPanel, { version: { ...version, number: 3, status, comments_locked: false }, role });
      assert.equal(Boolean(form(later)), status !== 'borrador' || role !== 'cliente');
      later.unmount();
    }
  }
  assert.equal(calls.some(c => c.options.method === 'POST'), false);
});

test('vacío, espacios y más de 2000 caracteres no envían solicitudes', async () => {
  setup();
  for (const value of ['', ' \t\n ', 'á'.repeat(2001), '😀'.repeat(2001)]) {
    const h = harness(CommentsPanel, { version, role: 'colaborador' });
    fill(h, value); await submit(h);
    assert.equal(calls.length, 0);
    assert.match(text(h.render()), /entre 1 y 2000/);
    h.unmount();
  }
});

test('límite de 2000 puntos Unicode y un carácter siguen siendo aceptados', async () => {
  setup();
  for (const value of [' x ', ` ${'😀'.repeat(2000)} `]) {
    const h = harness(CommentsPanel, { version, role: 'colaborador' });
    fill(h, value); await submit(h);
    assert.equal(JSON.parse(calls.filter(c => c.options.method === 'POST').at(-1).options.body).text, value.trim());
    assert.match(text(h.render()), /Comentario publicado/);
    h.unmount();
  }
});

test('doble envío síncrono publica una sola vez', async () => {
  setup();
  const pending = deferred();
  handler = async () => pending.promise;
  const h = harness(CommentsPanel, { version, role: 'colaborador' });
  fill(h, 'Legítimo');
  const first = submit(h), second = submit(h);
  await tick();
  assert.equal(calls.length, 1);
  assert.equal(find(h, n => n.type === 'fieldset').props.disabled, true);
  pending.resolve(response(saved, 201)); await Promise.all([first, second]);
  assert.match(text(h.render()), /Comentario publicado/);
  h.unmount();
});

test('aprobada oculta formulario con texto pendiente y mantiene el listado anterior', async () => {
  setup();
  const props = { version, role: 'colaborador' };
  const h = harness(CommentsPanel, props);
  fill(h, 'Pendiente sin publicar');
  const list = listNode(h);
  props.version = { ...version, status: 'aprobada' };
  assert.equal(form(h), undefined);
  assert.equal(listNode(h).type, list.type);
  assert.equal(listNode(h).key, list.key);
  assert.equal(calls.length, 0);
  h.unmount();
});

test('409 cierra formulario sin retirar comentarios; 400 permite corregir texto', async () => {
  setup();
  for (const status of [400, 403, 404, 409]) {
    handler = async () => response(status === 400 ? { text: ['Texto rechazado.'] } : { detail: 'Sin escritura.' }, status);
    const h = harness(CommentsPanel, { version, role: 'colaborador' });
    fill(h, 'Legítimo'); await submit(h);
    assert.ok(listNode(h));
    assert.equal(Boolean(form(h)), status === 400);
    assert.doesNotMatch(text(h.tree), /Comentario publicado/);
    if (status === 400) assert.match(text(h.tree), /Texto rechazado/);
    h.unmount();
  }
});

test('listado mantiene texto previo y paginación visible según respuesta autorizada', async () => {
  setup();
  const parent = harness(CommentsPanel, { version, role: 'cliente' });
  const node = listNode(parent);
  const visible = { ...saved, author_name: 'Cliente fixture', created_at: version.created_at, text: 'Anterior visible' };
  handler = async () => response({ ...page([visible]), count: 21, next: '?page=2' });
  const list = harness(node.type, node.props);
  list.render(); await tick();
  assert.match(text(list.render()), /Anterior visible/);
  const paginationNode = nodes(list.tree).find(n => n.type === Pagination);
  const pagination = harness(Pagination, paginationNode.props);
  assert.equal(button(pagination, 'Anterior').props.disabled, true);
  assert.equal(button(pagination, 'Siguiente').props.disabled, false);
  button(pagination, 'Siguiente').props.onClick();
  assert.equal(listNode(parent).props.page, 2);
  assert.doesNotMatch(text(list.tree), /Interno/);
  list.unmount(); parent.unmount();
});

test('cambios de cuenta y versión generan claves nuevas antes de cargar datos', () => {
  setup();
  const area = harness(DeliverableArea, {});
  const originalUser = user;
  const first = area.render().key;
  user = { ...user, id: 'otra-cuenta-fixture' };
  assert.notEqual(area.render().key, first);
  user = originalUser;
  const props = { deliverable, page: 1, refresh: 0, href: () => '/fixture' };
  const history = harness(VersionHistory, props);
  search = new URLSearchParams(`version=${version.id}`);
  const selected = find(history, n => typeof n.type === 'function' && n.props.id === version.id);
  search = new URLSearchParams('version=otra-version-fixture');
  const other = find(history, n => typeof n.type === 'function' && n.props.id === 'otra-version-fixture');
  assert.notEqual(selected.key, other.key);
  search = new URLSearchParams();
  history.unmount(); area.unmount();
});

test('seleccionar dos V1 de entregables distintos consulta y conserva comentarios por UUID', async () => {
  setup();
  const other = { ...version, id: 'b756c8cd-5047-4d52-87fb-c7614ca76dce',
    deliverable: '27f104da-7987-4e1b-aa65-582e489b0fc9', number: 1 };
  const firstText = 'Exclusivo de primera V1', secondText = 'Exclusivo de segunda V1';
  const newText = 'Publicado en segunda V1';
  const comments = new Map([
    [version.id, [{ ...saved, text: firstText }]],
    [other.id, [{ ...saved, id: 'comentario-segunda-fixture', version: other.id, text: secondText }]],
  ]);
  handler = async (url, options) => {
    const pathname = new URL(url).pathname;
    if (pathname === '/api/auth/csrf/') return response({ csrfToken: 'token-test' });
    for (const selected of [version, other]) {
      if (pathname === `/api/deliverables/${selected.deliverable}/versions/`) return response(page([selected]));
      if (pathname === `/api/versions/${selected.id}/`) return response(selected);
      if (pathname === `/api/versions/${selected.id}/comments/`) {
        const rows = comments.get(selected.id);
        if (options.method === 'POST') {
          const created = { ...saved, id: 'nuevo-comentario-fixture', version: selected.id,
            text: JSON.parse(options.body).text };
          rows.push(created);
          return response(created, 201);
        }
        return response(page(rows));
      }
    }
    throw new Error(`Solicitud sin fixture: ${pathname}`);
  };
  let previousKey;
  for (const selected of [version, other, version, other]) {
    search = new URLSearchParams(`version=${selected.id}`);
    const history = harness(VersionHistory, {
      deliverable: selected.deliverable, page: 1, refresh: 0,
      href: () => `/deliverables/${selected.deliverable}`,
    });
    const selection = find(history, n => typeof n.type === 'function' && n.props.id === selected.id);
    if (previousKey) assert.notEqual(selection.key, previousKey, 'La selección usó el número V1 como identidad');
    previousKey = selection.key;
    const detail = harness(selection.type, selection.props);
    detail.render(); await tick();
    const panelNode = find(detail, n => n.type === CommentsPanel);
    assert.equal(panelNode.props.version.number, 1);
    assert.equal(panelNode.props.version.id, selected.id);
    const panel = harness(panelNode.type, panelNode.props);
    const read = async () => {
      const node = find(panel, n => typeof n.type === 'function' && n.props.version === selected.id);
      const list = harness(node.type, node.props);
      list.render(); await tick();
      const content = text(list.render());
      list.unmount();
      return content;
    };
    const content = await read();
    assert.ok(content.includes(selected.id === version.id ? firstText : secondText));
    assert.ok(!content.includes(selected.id === version.id ? secondText : firstText));
    if (selected.id === other.id && comments.get(other.id).length === 1) {
      fill(panel, newText); await submit(panel);
      assert.ok((await read()).includes(newText), 'La recarga perdió el comentario publicado');
      const post = calls.filter(c => c.options.method === 'POST').at(-1);
      assert.equal(new URL(post.url).pathname, `/api/versions/${other.id}/comments/`);
    } else if (selected.id === other.id) assert.ok(content.includes(newText));
    else assert.ok(!content.includes(newText));
    panel.unmount(); detail.unmount(); history.unmount();
  }
  assert.equal(comments.get(version.id).length, 1);
  assert.equal(comments.get(other.id).length, 2);
  assert.ok(calls.every(c => c.options.credentials === 'same-origin' && c.options.cache === 'no-store'));
  search = new URLSearchParams();
});

for (const outcome of ['éxito', 'error']) {
  test(`desmontar aborta POST y descarta ${outcome} tardío`, async () => {
    setup();
    const pending = deferred();
    handler = async () => pending.promise;
    const h = harness(CommentsPanel, { version, role: 'colaborador' });
    fill(h, 'Texto anterior'); const attempt = submit(h); await tick();
    const signal = calls.at(-1).options.signal;
    h.unmount(); assert.equal(signal.aborted, true);
    const fresh = harness(CommentsPanel, { version: { ...version, id: 'otra-version' }, role: 'cliente' });
    if (outcome === 'éxito') pending.resolve(response(saved, 201));
    else pending.reject(new TypeError('Fallo tardío'));
    await attempt;
    assert.equal(h.lateWrites, 0);
    assert.equal(find(fresh, n => n.type === 'textarea').props.value, '');
    assert.doesNotMatch(text(fresh.tree), /Texto anterior|publicado|Fallo tardío/);
    fresh.unmount();
  });
  test(`desmontar aborta listado y descarta ${outcome} tardío`, async () => {
    setup();
    const pending = deferred();
    handler = async () => pending.promise;
    const parent = harness(CommentsPanel, { version, role: 'cliente' });
    const node = listNode(parent);
    const list = harness(node.type, node.props);
    list.render();
    const signal = calls.at(-1).options.signal;
    list.unmount(); parent.unmount();
    assert.equal(signal.aborted, true);
    if (outcome === 'éxito') pending.resolve(response(page([saved])));
    else pending.reject(new TypeError('Listado anterior'));
    await tick(); assert.equal(list.lateWrites, 0);
  });
}

test('respuesta incierta exige consulta y habilitación manual sin reintento automático', async () => {
  setup();
  let posts = 0;
  handler = async (url, options) => {
    if (options.method === 'POST') { posts++; throw new TypeError('Respuesta perdida'); }
    return response(page([saved]));
  };
  const h = harness(CommentsPanel, { version, role: 'cliente' });
  fill(h, 'Legítimo'); await submit(h);
  assert.equal(posts, 1);
  assert.match(text(h.render()), /No se pudo confirmar/);
  assert.match(text(h.tree), /Se consultaron 1 comentarios visibles/);
  assert.equal(find(h, n => n.type === 'fieldset').props.disabled, true);
  await submit(h); assert.equal(posts, 1);
  button(h, 'Habilitar publicación manual').props.onClick();
  assert.equal(find(h, n => n.type === 'fieldset').props.disabled, false);
  assert.equal(posts, 1);
  h.unmount();
});

test('consulta de un POST incierto también se aborta al cambiar de selección', async () => {
  setup();
  const pending = deferred();
  handler = async (url, options) => {
    if (options.method === 'POST') throw new TypeError('Respuesta perdida');
    return pending.promise;
  };
  const h = harness(CommentsPanel, { version, role: 'cliente' });
  fill(h, 'Legítimo'); const attempt = submit(h); await tick();
  assert.equal(calls.length, 2);
  h.unmount();
  assert.ok(calls.every(c => c.options.signal.aborted));
  pending.resolve(response(page([saved]))); await attempt;
  assert.equal(h.lateWrites, 0);
});

const dashboardData = (rows = []) => ({
  projects_count: 7, deliverables_count: 9,
  versions_by_status: { borrador: 3, en_revision: 2, cambios_solicitados: 1, aprobada: 4 },
  activity: page(rows),
});
const activity = kind => ({
  kind, id: version.id, version: version.id, deliverable,
  actor: user.id, actor_name: 'Actor fixture', created_at: version.created_at,
});

test('dashboard usa API existente, page, UUID y claves kind+id con estados de carga y vacío', async () => {
  setup();
  search = new URLSearchParams('page=2');
  const parent = harness(Dashboard, {}), node = parent.render();
  const data = dashboardData([activity('version'), activity('comment')]);
  handler = async () => response(data);
  const content = harness(node.type, node.props);
  assert.match(text(content.render()), /Cargando resumen/);
  await tick(); content.render();
  assert.equal(calls.at(-1).url, 'http://localhost:5174/api/dashboard/?page=2');
  assert.equal(calls.at(-1).options.cache, 'no-store');
  assert.equal(calls.at(-1).options.credentials, 'same-origin');
  const entries = nodes(content.tree).filter(n => n.type === 'li');
  assert.equal(entries.length, 2);
  assert.notEqual(entries[0].key, entries[1].key);
  const links = nodes(content.tree).filter(n => n.type === 'Link').map(n => n.props.to);
  assert.ok(links.includes(`/deliverables/${deliverable}?version=${version.id}`));
  assert.ok(links.includes(`/deliverables/${deliverable}`));
  content.unmount();
  handler = async () => response(dashboardData());
  const empty = harness(node.type, node.props);
  empty.render(); await tick();
  assert.match(text(empty.render()), /No hay actividad visible/);
  empty.unmount(); parent.unmount(); search = new URLSearchParams();
});

test('dashboard error permite reintentar y volver a la primera página', async () => {
  setup(); search = new URLSearchParams('page=2');
  handler = async () => response({ detail: 'No disponible' }, 403);
  const parent = harness(Dashboard, {}), node = parent.render();
  const content = harness(node.type, node.props);
  content.render(); await tick(); content.render();
  const error = nodes(content.tree).find(n => n.props.error?.status === 403);
  assert.ok(error);
  assert.ok(nodes(content.tree).some(n => n.props.to === '/dashboard?page=1'));
  handler = async () => response(dashboardData());
  error.props.retry(); content.render(); await tick();
  assert.match(text(content.render()), /No hay actividad visible/);
  content.unmount(); parent.unmount(); search = new URLSearchParams();
});

for (const outcome of ['éxito', 'error']) {
  test(`dashboard cambia cuenta/página, elimina datos y descarta ${outcome} tardío`, async () => {
    setup(); const originalUser = user, pending = deferred();
    const parent = harness(Dashboard, {}), old = parent.render();
    handler = async () => response(dashboardData([activity('comment')]));
    const previous = harness(old.type, old.props);
    previous.render(); await tick();
    assert.match(text(previous.render()), /Actor fixture/);
    // Start a refresh before switching accounts; ignore abort in the fetch fixture.
    handler = async () => pending.promise;
    const stale = harness(old.type, old.props); stale.render();
    const signal = calls.at(-1).options.signal;
    user = { ...user, id: 'cuenta-cliente-fixture', role: 'cliente' };
    const fresh = parent.render(); assert.notEqual(old.key, fresh.key);
    previous.unmount(); stale.unmount(); assert.equal(signal.aborted, true);
    const currentAccount = harness(fresh.type, fresh.props);
    handler = async () => response({ ...dashboardData(), projects_count: 0, deliverables_count: 0 });
    assert.doesNotMatch(text(currentAccount.render()), /Actor fixture/);
    await tick(); assert.doesNotMatch(text(currentAccount.render()), /Actor fixture|Borrador/);
    if (outcome === 'éxito') pending.resolve(response(dashboardData([activity('version')])));
    else pending.reject(new TypeError('Error anterior'));
    await tick(); assert.equal(stale.lateWrites, 0);
    assert.doesNotMatch(text(currentAccount.render()), /Actor fixture|Error anterior/);
    search = new URLSearchParams('page=2'); assert.notEqual(parent.render().key, fresh.key);
    user = null; assert.equal(parent.render(), null);
    user = originalUser; search = new URLSearchParams(); currentAccount.unmount(); parent.unmount();
  });
}
