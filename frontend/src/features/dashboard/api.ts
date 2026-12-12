import { api } from '../../lib/http';
import type { DashboardData } from './types';

export function getDashboard(page: number, signal?: AbortSignal) {
  return api<DashboardData>(`/api/dashboard/?page=${page}`, { signal });
}
