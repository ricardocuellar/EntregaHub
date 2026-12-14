import type { DeliveryVersion, Page } from '../deliveries/types';

export type Activity = {
  kind: 'version' | 'comment' | 'submission' | 'decision';
  id: string;
  version: string;
  deliverable: string;
  actor: string;
  actor_name: string;
  created_at: string;
};

export type DashboardData = {
  projects_count: number;
  deliverables_count: number;
  versions_by_status: Record<DeliveryVersion['status'], number>;
  activity: Page<Activity>;
};
