import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ApiError, apiErrorMessage, fieldErrors } from '../../lib/http';
import { createComment, getCommentHistory, getComments, uncertainPost } from './api';
import { Count, HistoryMessage, HistoryMeta, LoadError, Pagination, useLoad } from './historyUi';
import type { DeliveryVersion } from './types';

function CommentList({ version, page, onPage }: {
  version: string; page: number; onPage: (page: number) => void;
}) {
  const load = useCallback((signal: AbortSignal) => getComments(version, page, signal), [version, page]);
  const { state, retry } = useLoad(load);
  return <div aria-busy={state.status === 'loading'}>
    {state.status === 'loading' && <HistoryMessage>Cargando comentarios…</HistoryMessage>}
    {state.status === 'error' && <><LoadError error={state.error} retry={retry} />
      {page > 1 && <button type="button" onClick={() => onPage(1)}>Primera página de comentarios</button>}</>}
    {state.status === 'ready' && <>
      {state.data.results.length === 0 ? <HistoryMessage>No hay comentarios visibles.</HistoryMessage> : <>
        <Count label="Comentarios" page={page} count={state.data.count} length={state.data.results.length} />
        <ul className="history-list comment-list">{state.data.results.map(comment => <li className="card history-card" key={comment.id}>
          <HistoryMeta author={comment.author_name} date={comment.created_at} />
          {comment.is_internal && <p><span className="tag">Interno · solo equipo</span></p>}
          <p className="project-description">{comment.text}</p>
        </li>)}</ul>
      </>}
      <Pagination data={state.data} page={page} onPage={onPage} label="Paginación de comentarios" />
    </>}
  </div>;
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
  const [closed, setClosed] = useState<number | null>(null);
  const sending = useRef(false);
  const mutation = useRef<AbortController | null>(null);
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const checkButton = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  const textId = useId();
  useEffect(() => () => mutation.current?.abort(), []);
  const team = role === 'administrador' || role === 'colaborador';
  const commentsLocked = version.comments_locked || version.status === 'aprobada' || closed === 409;
  const canComment = !closed && !commentsLocked && (version.status === 'en_revision' || version.status === 'cambios_solicitados'
    || (team && version.status === 'borrador'));

  useEffect(() => {
    if (busy || !restoreFocus.current) return;
    restoreFocus.current = false;
    // A disabled fieldset may send focus to the document. Do not take it
    // back if the user has moved outside this panel while waiting.
    if (document.activeElement === document.body || panel.current?.contains(document.activeElement)) {
      (uncertain ? checkButton.current : canComment ? textarea.current : heading.current)?.focus();
    }
  }, [busy, uncertain, canComment]);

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
    restoreFocus.current = !!panel.current?.contains(document.activeElement);
    setBusy(true);
    setError('');
    setNotice('');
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
      textarea.current?.focus();
      return;
    }
    sending.current = true;
    restoreFocus.current = event.currentTarget.contains(document.activeElement);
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
          setClosed(error.status);
          reload();
        }
      }
    } finally {
      sending.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section ref={panel} className="project-area history-area comments-panel" aria-label="Comentarios de la versión">
    <h5 ref={heading} tabIndex={-1}>Comentarios · V{version.number}</h5>
    <CommentList key={`${page}:${refresh}`} version={version.id} page={page} onPage={page => {
      setPage(page);
      heading.current?.focus();
    }} />
    {team && version.status === 'borrador' && <p>Los comentarios del borrador son internos y seguirán ocultos al cliente al enviar a revisión.</p>}
    {commentsLocked ? <p role="status">Los comentarios están cerrados porque esta versión o una posterior del mismo entregable fue aprobada. La conversación se conserva.</p>
      : !canComment && <p role="status">Esta versión no admite nuevos comentarios o ya no tienes acceso.</p>}
    {canComment && <form onSubmit={submit} aria-busy={busy}>
      <fieldset disabled={busy || uncertain || !canComment} className="admin-fields">
        <label htmlFor={textId}>Comentario
          <textarea ref={textarea} id={textId} name="text" value={text} required rows={4}
            aria-invalid={!!fields.text?.length || undefined}
            aria-describedby={`${textId}-hint${fields.text?.length ? ` ${textId}-errors` : ''}`}
            onChange={event => { setText(event.target.value); setFields({}); }} />
        </label>
        <p id={`${textId}-hint`} className="muted">Entre 1 y 2000 caracteres, sin contar espacios externos.</p>
        {!!fields.text?.length && <div id={`${textId}-errors`} role="alert">
          {fields.text.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <button type="submit">{busy ? 'Esperando respuesta…' : 'Publicar comentario'}</button>
      </fieldset>
    </form>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {uncertain && <div className="comment-uncertain" aria-busy={busy}>
      <p>Resultado incierto: el comentario podría haberse guardado. La consulta no confirma que la solicitud haya terminado.
        Repetir la publicación puede duplicarlo; los comentarios no tienen garantía de idempotencia.</p>
      <button ref={checkButton} type="button" disabled={busy} onClick={() => void checkAgain()}>Volver a consultar comentarios</button>
      {checked && <button type="button" className="secondary" disabled={busy} onClick={() => {
        restoreFocus.current = true;
        setUncertain(false);
        setError('');
        setNotice('Publicación manual habilitada. Revisa los comentarios para evitar duplicados.');
      }}>Habilitar publicación manual</button>}
    </div>}
  </section>;
}
