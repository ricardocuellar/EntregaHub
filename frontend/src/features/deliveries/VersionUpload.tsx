import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, apiErrorMessage, fieldErrors } from '../../lib/http';
import { downloadHref, getVersionHistory, pdfError, uncertainPost, uploadVersion } from './api';
import type { DeliveryVersion } from './types';

export function VersionUpload({ deliverable, onSaved, onHistoryChanged }: {
  deliverable: string;
  onSaved: (version: DeliveryVersion) => void;
  onHistoryChanged: () => void;
}) {
  const [pdf, setPdf] = useState<File | null>(null);
  const input = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fields, setFields] = useState<Record<string, string[]>>({});
  const [uncertain, setUncertain] = useState(false);
  const [history, setHistory] = useState<DeliveryVersion[] | null>(null);
  const sending = useRef(false);
  const mutation = useRef<AbortController | null>(null);
  const baseline = useRef(new Set<string>());
  useEffect(() => () => mutation.current?.abort(), []);

  async function consultHistory(controller: AbortController) {
    setHistory(null);
    try {
      const rows = await getVersionHistory(deliverable, controller.signal);
      if (!controller.signal.aborted) {
        setHistory(rows.filter(row => !baseline.current.has(row.id)));
        onHistoryChanged();
      }
    } catch (error) {
      if (!controller.signal.aborted) setError(apiErrorMessage(error,
        'No se pudo consultar el historial. Consulta de nuevo antes de habilitar un reintento.'));
    }
  }

  async function checkAgain() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    const controller = new AbortController();
    mutation.current = controller;
    await consultHistory(controller);
    sending.current = false;
    if (!controller.signal.aborted) setBusy(false);
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending.current || uncertain) return;
    setError('');
    setFields({});
    const validation = pdfError(pdf);
    if (validation || !pdf) {
      setFields({ pdf: [validation] });
      return;
    }
    sending.current = true;
    setBusy(true);
    const controller = new AbortController();
    mutation.current = controller;
    let posted = false;
    try {
      const before = await getVersionHistory(deliverable, controller.signal);
      if (controller.signal.aborted) return;
      baseline.current = new Set(before.map(row => row.id));
      posted = true;
      const saved = await uploadVersion(deliverable, pdf, controller.signal);
      if (!saved?.id) throw new Error('Respuesta de carga incompleta.');
      if (!controller.signal.aborted) {
        setPdf(null);
        if (input.current) input.current.value = '';
        onSaved(saved);
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if (posted && uncertainPost(error)) {
        setUncertain(true);
        setError('No se pudo confirmar la carga. Se consultará el historial antes de permitir un reintento.');
        await consultHistory(controller);
      } else {
        const fields = fieldErrors(error, ['pdf']);
        setFields(fields);
        setError(apiErrorMessage(error, posted ? 'No se pudo subir el PDF.'
          : 'No se pudo consultar el historial previo. No se ha enviado el PDF.', fields));
        if (error instanceof ApiError && error.status === 409) {
          setError(`Conflicto (409). ${apiErrorMessage(error, 'Ya existe un borrador o revisión abierta.')}`);
          onHistoryChanged();
        }
      }
    } finally {
      sending.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section className="card" aria-labelledby="version-upload-heading">
    <h3 id="version-upload-heading">Subir nueva versión</h3>
    <p>PDF de hasta 10 MiB inclusive (10 485 760 bytes). El servidor valida su estructura.
      La nueva versión se crea como borrador.</p>
    <form onSubmit={upload} aria-busy={busy}>
      <fieldset disabled={busy || uncertain} className="admin-fields">
        <label htmlFor="version-pdf">Archivo PDF
          <input ref={input} id="version-pdf" name="pdf" type="file" accept=".pdf,application/pdf" required
            aria-invalid={!!fields.pdf?.length || undefined}
            aria-describedby={`version-pdf-info${fields.pdf?.length ? ' version-pdf-errors' : ''}`}
            onChange={event => {
              const selected = event.target.files?.[0] ?? null;
              setPdf(selected);
              const error = pdfError(selected);
              setFields(error ? { pdf: [error] } : {});
              setError('');
            }} />
        </label>
        <p id="version-pdf-info" className="project-description">{pdf
          ? `${pdf.name} — ${pdf.size.toLocaleString('es-MX')} bytes (${(pdf.size / 1048576).toFixed(2)} MiB)`
          : 'Ningún archivo seleccionado.'}</p>
        {!!fields.pdf?.length && <div id="version-pdf-errors" role="alert">
          {fields.pdf.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <button type="submit" disabled={!!pdfError(pdf)}>{busy ? 'Esperando respuesta…' : 'Subir PDF'}</button>
      </fieldset>
      {busy && <p role="status">Esperando respuesta del servidor. No cierres esta pantalla.</p>}
      {error && <p role="alert">{error}</p>}
      {uncertain && <div>
        <p>La carga podría haberse guardado. Revisa el historial antes de repetirla.</p>
        {history !== null && <>
          <p role="status">Historial consultado. {history.length} versión(es) nueva(s) desde el intento.
            La consulta no confirma qué archivo se guardó ni que una solicitud pendiente haya terminado.</p>
          <ul>{history.map(row => {
            const href = downloadHref(row);
            return <li key={row.id}>V{row.number} — {row.author_name} — {row.status}
              {href && <> — <a href={href}>Descargar PDF</a></>}</li>;
          })}</ul>
          <button type="button" className="secondary" disabled={busy} onClick={() => {
            setUncertain(false);
            setError('Reintento manual habilitado. Comprueba el historial antes de volver a subir el PDF.');
          }}>Habilitar reintento manual</button>
        </>}
        <button type="button" className="secondary" disabled={busy} onClick={() => void checkAgain()}>
          Volver a consultar historial
        </button>
      </div>}
    </form>
  </section>;
}
