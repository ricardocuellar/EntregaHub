import { api, ApiError } from '../../lib/http';
import { allPages, send } from '../projects/api';
import type { Decision, DecisionAction, Comment, Deliverable, DeliverableInput, DeliveryVersion, Page } from './types';

export const DELIVERIES_PAGE_SIZE = 20;
export const MAX_PDF_BYTES = 10 * 1024 * 1024;

const deliverablesPath = (project: string) => `/api/projects/${encodeURIComponent(project)}/deliverables/`;
const versionsPath = (deliverable: string) => `/api/deliverables/${encodeURIComponent(deliverable)}/versions/`;
const commentsPath = (version: string) => `/api/versions/${encodeURIComponent(version)}/comments/`;

export function getComments(version: string, page: number, signal?: AbortSignal) {
  return api<Page<Comment>>(`${commentsPath(version)}?page=${page}`, { signal });
}

export function createComment(version: string, text: string, signal?: AbortSignal) {
  return send<Comment>(commentsPath(version), 'POST', { text }, signal);
}

export function getCommentHistory(version: string, signal?: AbortSignal) {
  return allPages<Comment>(commentsPath(version), signal);
}

export function getDeliverables(project: string, page: number, signal?: AbortSignal) {
  return api<Page<Deliverable>>(`${deliverablesPath(project)}?page=${page}`, { signal });
}

export function getDeliverable(id: string, signal?: AbortSignal) {
  return api<Deliverable>(`/api/deliverables/${encodeURIComponent(id)}/`, { signal });
}

export function createDeliverable(project: string, data: DeliverableInput, signal?: AbortSignal) {
  return send<Deliverable>(deliverablesPath(project), 'POST', data, signal);
}

export function getVersions(deliverable: string, page: number, signal?: AbortSignal) {
  return api<Page<DeliveryVersion>>(`${versionsPath(deliverable)}?page=${page}`, { signal });
}

export async function getVersion(deliverable: string, id: string, signal?: AbortSignal) {
  const version = await api<DeliveryVersion>(`/api/versions/${encodeURIComponent(id)}/`, { signal });
  if (version.deliverable !== deliverable) throw new ApiError(404, 'Versión no disponible.');
  return version;
}

export function uploadVersion(deliverable: string, pdf: File, signal?: AbortSignal) {
  const body = new FormData();
  body.append('pdf', pdf);
  return api<DeliveryVersion>(versionsPath(deliverable), { method: 'POST', body, signal });
}

// Consultar todas las páginas evita ofrecer un reintento basándose solo en la
// página visible. El backend actual no tiene claves de idempotencia para POST.
export function getDeliverableHistory(project: string, signal?: AbortSignal) {
  return allPages<Deliverable>(deliverablesPath(project), signal);
}

export function getVersionHistory(deliverable: string, signal?: AbortSignal) {
  return allPages<DeliveryVersion>(versionsPath(deliverable), signal);
}

export function uncertainPost(error: unknown) {
  return !(error instanceof ApiError) || error.status >= 500;
}

export function pdfError(pdf: File | null) {
  if (!pdf) return 'Selecciona un archivo PDF.';
  if (!/\.pdf$/i.test(pdf.name)) return 'El archivo debe tener extensión .pdf.';
  if (pdf.size === 0) return 'El PDF no puede estar vacío.';
  if (pdf.size > MAX_PDF_BYTES) return 'El PDF no puede superar 10 MiB (10 485 760 bytes).';
  return '';
}

// La descarga es una navegación normal al endpoint autorizado, nunca api JSON
// ni una ruta del almacenamiento. Rechazar incluso URLs absolutas del servidor.
export function downloadHref(version: DeliveryVersion) {
  const expected = `/api/versions/${encodeURIComponent(version.id)}/download/`;
  return version.download_url === expected ? expected : null;
}

export function submitReview(version: string, signal?: AbortSignal) {
  return api<DeliveryVersion>(`/api/versions/${encodeURIComponent(version)}/submit-review/`, {
    method: 'POST', signal,
  });
}


export function createDecision(version: string, action: DecisionAction, request_id: string, signal?: AbortSignal) {
  return send<Decision>(`/api/versions/${encodeURIComponent(version)}/decisions/`, 'POST', { action, request_id }, signal);
}
