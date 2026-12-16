import { useEffect, useRef, useState } from 'react';
import { ApiError, apiErrorMessage } from '../../lib/http';
import { createDecision, getVersion } from './api';
import { matchesDecision, readDecisionAttempt, removeDecisionAttempt, writeDecisionAttempt, type DecisionAttempt } from './decisionAttempt';
import type { DecisionAction, DeliveryVersion } from './types';

export function DecisionSummary({ version }: { version: DeliveryVersion }) {
  const decision = version.decision;
  if (!decision) return ['aprobada', 'cambios_solicitados'].includes(version.status)
    ? <p>Sin registro de decisión para esta versión histórica.</p> : null;
  return <div aria-label="Decisión registrada">
    <p>{decision.action === 'aprobar' ? 'Aprobada' : 'Cambios solicitados'} por {decision.actor_name}.</p>
    <time dateTime={decision.created_at}>{new Date(decision.created_at).toLocaleString('es-MX')}</time>
  </div>;
}

export function DecisionPanel({ version, user, onUpdated }: {
  version: DeliveryVersion;
  user: { id: string; role: string };
  onUpdated: (version: DeliveryVersion) => void;
}) {
  const [initial] = useState(() => {
    try { return { attempt: readDecisionAttempt(user.id, version.id), error: '' }; }
    catch { return { attempt: null, error: 'No se puede recuperar el intento guardado. No se enviará otra decisión.' }; }
  });
  const [attempt, setAttempt] = useState<DecisionAttempt | null>(initial.attempt);
  const pending = useRef(attempt);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(Boolean(initial.error));
  const [message, setMessage] = useState(initial.error);
  const request = useRef<AbortController | null>(null);

  function finish(text: string) {
    // A storage failure must not turn a known result into a new attempt.
    try { removeDecisionAttempt(user.id, version.id); } catch { /* Keep UI resolved. */ }
    pending.current = null;
    setAttempt(null);
    setBlocked(true);
    setMessage(text);
  }

  async function reconcile(current: DecisionAttempt, signal: AbortSignal) {
    try {
      const latest = await getVersion(version.deliverable, version.id, signal);
      if (signal.aborted) return;
      if (matchesDecision(latest.decision, user.id, version.id, current)) {
        finish('Decisión confirmada.');
        onUpdated(latest);
      } else if (latest.decision) {
        finish('La revisión tiene otra decisión. El intento no se volverá a enviar.');
        onUpdated(latest);
      } else {
        setMessage('Resultado sin confirmar. Puedes reintentar el mismo intento.');
      }
    } catch {
      if (!signal.aborted) setMessage('No se pudo consultar el resultado. Puedes consultar de nuevo o reintentar el mismo intento.');
    }
  }

  useEffect(() => {
    if (user.role !== 'cliente' || !pending.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    void reconcile(pending.current, controller.signal).finally(() => {
      if (!controller.signal.aborted) { request.current = null; setBusy(false); }
    });
    return () => { controller.abort(); request.current?.abort(); };
  }, []);
  useEffect(() => () => { request.current?.abort(); }, []);

  async function send(action: DecisionAction) {
    if (request.current || blocked || user.role !== 'cliente') return;
    const current = pending.current ?? { request_id: crypto.randomUUID(), action, state: 'sending' as const };
    if (current.action !== action) return;
    try { writeDecisionAttempt(user.id, version.id, { ...current, state: 'sending' }); }
    catch { setBlocked(true); setMessage('No se pudo guardar el intento. No se envió la decisión.'); return; }
    pending.current = current;
    setAttempt(current);
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setMessage('');
    try {
      const decision = await createDecision(version.id, current.action, current.request_id, controller.signal);
      if (controller.signal.aborted) return;
      if (!matchesDecision(decision, user.id, version.id, current)) throw new Error('Respuesta incierta.');
      finish('Decisión confirmada.');
      onUpdated({ ...version, decision, status: decision.action === 'aprobar' ? 'aprobada' : 'cambios_solicitados',
        comments_locked: version.comments_locked || decision.action === 'aprobar' });
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 409) {
        finish('Conflicto: la clave o la revisión ya están resueltas. No se reenviará con otra clave.');
        try {
          const latest = await getVersion(version.deliverable, version.id, controller.signal);
          if (!controller.signal.aborted) onUpdated(latest);
        } catch { /* The definitive conflict remains visible even if the read fails. */ }
      } else {
        const uncertain: DecisionAttempt = { ...current, state: 'uncertain' };
        pending.current = uncertain;
        setAttempt(uncertain);
        try { writeDecisionAttempt(user.id, version.id, uncertain); } catch { /* Original sending entry remains. */ }
        setMessage(apiErrorMessage(error, 'Resultado sin confirmar.'));
        await reconcile(uncertain, controller.signal);
      }
    } finally {
      if (!controller.signal.aborted) { request.current = null; setBusy(false); }
    }
  }

  async function consult() {
    if (request.current || !pending.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try { await reconcile(pending.current, controller.signal); }
    finally { if (!controller.signal.aborted) { request.current = null; setBusy(false); } }
  }

  if (user.role !== 'cliente') return null;
  return <div aria-label="Decidir revisión" aria-busy={busy}>
    {message && <p role="status">{message}</p>}
    {!blocked && (attempt ? <>
      <p>Intento pendiente: {attempt.action === 'aprobar' ? 'aprobar' : 'solicitar cambios'}.</p>
      <button type="button" disabled={busy} onClick={() => void consult()}>Consultar resultado</button>
      <button type="button" disabled={busy} onClick={() => void send(attempt.action)}>Reintentar el mismo intento</button>
    </> : version.status === 'en_revision' && !version.decision && <>
      <button type="button" disabled={busy} onClick={() => void send('aprobar')}>Aprobar</button>
      <button type="button" disabled={busy} onClick={() => void send('solicitar_cambios')}>Solicitar cambios</button>
    </>)}
  </div>;
}
