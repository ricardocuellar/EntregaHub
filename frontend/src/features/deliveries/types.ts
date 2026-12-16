export type { Page } from '../projects/types';

export type Deliverable = {
  id: string;
  project: string;
  title: string;
  description: string;
  target_date: string;
  created_by: string;
  created_at: string;
};

export type DeliverableInput = Pick<Deliverable, 'title' | 'description' | 'target_date'>;

export type DeliveryVersion = {
  id: string;
  deliverable: string;
  number: number;
  author: string;
  author_name: string;
  created_at: string;
  status: 'borrador' | 'en_revision' | 'cambios_solicitados' | 'aprobada';
  comments_locked: boolean;
  download_url: string;
  submitted_by: string | null;
  submitted_at: string | null;
  decision: Decision | null;
};

export type Comment = {
  id: string;
  version: string;
  author: string;
  author_name: string;
  text: string;
  created_at: string;
  is_internal: boolean;
};


export type DecisionAction = 'aprobar' | 'solicitar_cambios';
export type Decision = {
  id: string;
  version: string;
  actor: string;
  actor_name: string;
  action: DecisionAction;
  request_id: string;
  created_at: string;
};
