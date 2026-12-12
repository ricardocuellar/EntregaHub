import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, apiErrorMessage, fieldErrors } from '../../lib/http';
import { createComment, DELIVERIES_PAGE_SIZE, getCommentHistory, getComments, uncertainPost } from './api';
import { Count, LoadError, useLoad } from './historyUi';
import type { DeliveryVersion } from './types';

function CommentList({ version, page, onPage }: {
  version: string; page: number; onPage: (page: number) => void;
}) {
  const load = useCallback((signal: AbortSignal) => getComments(version, page, signal), [version, page]);
  const { state, retry } = useLoad(load);
  return <>
    {state.status === 'loading' && <p role="status">Cargando comentarios…</p>}
    {state.status === 'error' && <><LoadError error={state.error} retry={retry} />
      {page > 1 && <button type="button" onClick={() => onPage(1)}>Primera página de comentarios</button>}</>}
    {state.status === 'ready' && <>
      {state.data.results.length === 0 ? <p role="status">No hay comentarios visibles.</p> : <>
        <Count label="Comentarios" page={page} count={state.data.count} length={state.data.results.length} />
        <ul className="project-list">{state.data.results.map(comment => <li className="card" key={comment.id}>
          <p><strong>{comment.author_name}</strong> — <time dateTime={comment.created_at}>
            {new Date(comment.created_at).toLocaleString('es-MX')}</time></p>
          {comment.is_internal && <p><span className="tag">Interno · solo equipo</span></p>}
          <p className="project-description">{comment.text}</p>
        </li>)}</ul>
      </>}
      <nav className="pagination" aria-label="Paginación de comentarios">
        <button type="button" className="secondary" disabled={!state.data.previous}
          onClick={() => onPage(page - 1)}>Anterior</button>
        <span>Página {page} de {Math.max(1, Math.ceil(state.data.count / DELIVERIES_PAGE_SIZE))}</span>
        <button type="button" className="secondary" disabled={!state.data.next}
          onClick={() => onPage(page + 1)}>Siguiente</button>
      </nav>
    </>}
  </>;
}

export function CommentsPanel({ version, role }: { version: DeliveryVersion; role: string }) {
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [fields, setFields] = useState<Record<string, string[]>>({});
  const [uncertain, setUncertain] = useState(false);
  const [checked, setChecked] = useState(false);
  const [closed, setClosed] = useState(false);
  const sending = useRef(false);
  const mutation = useRef<AbortController | null>(null);
  useEffect(() => () => mutation.current?.abort(), []);
  const team = role === 'administrador' || role === 'colaborador';
  const canComment = !closed && (version.status === 'en_revision' || version.status === 'cambios_solicitados'
    || (team && version.status === 'borrador'));

  function reload() {
    setPage(1);
    setRefresh(value => value + 1);
  }

  async function consult(controller: AbortController) {
    setChecked(false);
    try {
      const rows = await getCommentHistory(version.id, controller.signal);
      if (controller.signal.aborted) return;
      setChecked(true);
      setNotice(`Se consultaron ${rows.length} comentarios visibles. Revisa la lista antes de volver a publicar.`);
    } catch (error) {
      if (!controller.signal.aborted) setError(apiErrorMessage(error, 'No se pudieron consultar los comentarios.'));
    } finally {
      if (!controller.signal.aborted) reload();
    }
  }

  async function checkAgain() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError('');
    const controller = new AbortController();
    mutation.current = controller;
    try {
      await consult(controller);
    } finally {
      sending.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending.current || uncertain || !canComment) return;
    setError('');
    setNotice('');
    setFields({});
    const trimmed = text.trim();
    if (!trimmed || Array.from(trimmed).length > 2000) {
      setFields({ text: ['Escribe entre 1 y 2000 caracteres después de quitar espacios externos.'] });
      return;
    }
    sending.current = true;
    setBusy(true);
    const controller = new AbortController();
    mutation.current = controller;
    try {
      const saved = await createComment(version.id, trimmed, controller.signal);
      if (!saved?.id || saved.version !== version.id) throw new Error('Respuesta incompleta.');
      if (!controller.signal.aborted) {
        setText('');
        setNotice('Comentario publicado.');
        reload();
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if (uncertainPost(error)) {
        setUncertain(true);
        setError('No se pudo confirmar la publicación. Se consultarán los comentarios.');
        await consult(controller);
      } else {
        const fields = fieldErrors(error, ['text']);
        setFields(fields);
        setError(apiErrorMessage(error, 'No se pudo publicar el comentario.', fields));
        if (error instanceof ApiError && [403, 404, 409].includes(error.status)) {
          setClosed(true);
          reload();
        }
      }
    } finally {
      sending.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section className="project-area" aria-label="Comentarios de la versión">
    <h5>Comentarios</h5>
    <CommentList key={`${page}:${refresh}`} version={version.id} page={page} onPage={setPage} />
    {team && version.status === 'borrador' && <p>Los comentarios del borrador son internos y seguirán ocultos al cliente al enviar a revisión.</p>}
    {!canComment && <p role="status">Esta versión no admite nuevos comentarios o ya no tienes acceso.</p>}
    {(canComment || text.length > 0) && <form onSubmit={submit} aria-busy={busy}>
      <fieldset disabled={busy || uncertain || !canComment} className="admin-fields">
        <label htmlFor="comment-text">Comentario
          <textarea id="comment-text" name="text" value={text} required rows={4}
            aria-invalid={!!fields.text?.length || undefined}
            aria-describedby={fields.text?.length ? 'comment-text-errors' : undefined}
            onChange={event => { setText(event.target.value); setFields({}); }} />
        </label>
        {!!fields.text?.length && <div id="comment-text-errors" role="alert">
          {fields.text.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <button type="submit">{busy ? 'Esperando respuesta…' : 'Publicar comentario'}</button>
      </fieldset>
    </form>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {uncertain && <div>
      <p>El comentario podría haberse guardado. La consulta no confirma que la solicitud haya terminado.
        Repetir la publicación puede duplicarlo; los comentarios no tienen garantía de idempotencia.</p>
      <button type="button" disabled={busy} onClick={() => void checkAgain()}>Volver a consultar comentarios</button>
      {checked && <button type="button" className="secondary" disabled={busy} onClick={() => {
        setUncertain(false);
        setNotice('Publicación manual habilitada. Revisa los comentarios para evitar duplicados.');
      }}>Habilitar publicación manual</button>}
    </div>}
  </section>;
}
