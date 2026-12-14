import { useEffect, useRef, useState } from 'react';
import { apiErrorMessage } from '../../lib/http';
import { submitReview } from './api';
import type { DeliveryVersion } from './types';

export function ReviewActions({ version, role, onSubmitted }: {
  version: DeliveryVersion; role: string; onSubmitted: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  if (!['administrador', 'colaborador'].includes(role) || version.status !== 'borrador') return null;
  async function submit() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError('');
    try {
      await submitReview(version.id, controller.signal);
      if (!controller.signal.aborted) onSubmitted();
    } catch (error) {
      if (!controller.signal.aborted) setError(apiErrorMessage(error, 'No se pudo confirmar el envío. Puedes reintentarlo.'));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <div aria-busy={busy}>
    <button type="button" disabled={busy} onClick={() => void submit()}>
      {busy ? 'Enviando…' : 'Enviar a revisión'}
    </button>
    {error && <p role="alert">{error}</p>}
  </div>;
}
