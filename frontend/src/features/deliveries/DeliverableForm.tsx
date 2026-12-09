import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { apiErrorMessage, fieldErrors } from '../../lib/http';
import { createDeliverable, getDeliverableHistory, uncertainPost } from './api';
import type { Deliverable } from './types';

export function DeliverableForm({ project, onSaved, onCancel }: {
  project: string;
  onSaved: (deliverable: Deliverable) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [targetDate, setTargetDate] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fields, setFields] = useState<Record<string, string[]>>({});
  const [uncertain, setUncertain] = useState(false);
  const [history, setHistory] = useState<Deliverable[] | null>(null);
  const sending = useRef(false);
  const mutation = useRef<AbortController | null>(null);
  const baseline = useRef(new Set<string>());
  useEffect(() => () => mutation.current?.abort(), []);

  async function consultHistory(controller: AbortController) {
    setHistory(null);
    try {
      const rows = await getDeliverableHistory(project, controller.signal);
      if (!controller.signal.aborted) setHistory(rows.filter(row => !baseline.current.has(row.id)));
    } catch (error) {
      if (!controller.signal.aborted) setError(apiErrorMessage(error,
        'No se pudo consultar el listado. Consulta de nuevo antes de habilitar un reintento.'));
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

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending.current || uncertain) return;
    setError('');
    setFields({});
    if (!title.trim()) {
      setFields({ title: ['Escribe al menos un carácter distinto de espacios.'] });
      return;
    }
    sending.current = true;
    setBusy(true);
    const controller = new AbortController();
    mutation.current = controller;
    let posted = false;
    try {
      const before = await getDeliverableHistory(project, controller.signal);
      if (controller.signal.aborted) return;
      baseline.current = new Set(before.map(row => row.id));
      posted = true;
      const saved = await createDeliverable(project, {
        title: title.trim(), description: description.trim(), target_date: targetDate,
      }, controller.signal);
      if (!saved?.id) throw new Error('Respuesta de creación incompleta.');
      if (!controller.signal.aborted) onSaved(saved);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (posted && uncertainPost(error)) {
        setUncertain(true);
        setError('No se pudo confirmar la creación. Se consultará el listado antes de permitir un reintento.');
        await consultHistory(controller);
      } else {
        const fields = fieldErrors(error, ['title', 'description', 'target_date']);
        setFields(fields);
        setError(apiErrorMessage(error, posted ? 'No se pudo crear el entregable.'
          : 'No se pudo consultar el listado previo. No se ha enviado la creación.', fields));
      }
    } finally {
      sending.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section className="card" aria-labelledby="deliverable-form-heading">
    <h3 id="deliverable-form-heading">Crear entregable</h3>
    <form onSubmit={save} aria-busy={busy}>
      <fieldset disabled={busy || uncertain} className="admin-fields">
        <label htmlFor="deliverable-title">Título
          <input id="deliverable-title" name="title" required maxLength={150} value={title}
            onChange={event => setTitle(event.target.value)}
            aria-invalid={!!fields.title?.length || undefined}
            aria-describedby={fields.title?.length ? 'deliverable-title-errors' : undefined} />
        </label>
        {!!fields.title?.length && <div id="deliverable-title-errors" role="alert">
          {fields.title.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <label htmlFor="deliverable-description">Descripción (opcional)
          <textarea id="deliverable-description" name="description" maxLength={2000} rows={5}
            value={description} onChange={event => setDescription(event.target.value)}
            aria-invalid={!!fields.description?.length || undefined}
            aria-describedby={fields.description?.length ? 'deliverable-description-errors' : undefined} />
        </label>
        {!!fields.description?.length && <div id="deliverable-description-errors" role="alert">
          {fields.description.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <label htmlFor="deliverable-target-date">Fecha objetivo
          <input id="deliverable-target-date" name="target_date" type="date" required value={targetDate}
            onChange={event => setTargetDate(event.target.value)}
            aria-invalid={!!fields.target_date?.length || undefined}
            aria-describedby={fields.target_date?.length ? 'deliverable-target-date-errors' : undefined} />
        </label>
        {!!fields.target_date?.length && <div id="deliverable-target-date-errors" role="alert">
          {fields.target_date.map((message, index) => <p key={index}>{message}</p>)}
        </div>}
        <button type="submit">{busy ? 'Guardando…' : 'Crear entregable'}</button>
      </fieldset>
      {busy && <p role="status">Esperando respuesta del servidor…</p>}
      {error && <p role="alert">{error}</p>}
      {uncertain && <div>
        <p>La creación podría haberse guardado. Revisa los entregables nuevos antes de repetirla.</p>
        {history !== null && <>
          <p role="status">Listado consultado. {history.length} entregable(s) nuevo(s) desde el intento.
            La consulta no confirma la autoría de este intento ni que una solicitud pendiente haya terminado.</p>
          <ul>{history.map(row => <li key={row.id}><Link to={`/deliverables/${row.id}`}>{row.title}</Link></li>)}</ul>
          <button type="button" className="secondary" disabled={busy} onClick={() => {
            setUncertain(false);
            setError('Reintento manual habilitado. Repetir la creación puede duplicar el entregable.');
          }}>Habilitar reintento manual (puede duplicar)</button>
        </>}
        <button type="button" className="secondary" disabled={busy} onClick={() => void checkAgain()}>
          Volver a consultar listado
        </button>
      </div>}
      <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cerrar formulario</button>
    </form>
  </section>;
}
