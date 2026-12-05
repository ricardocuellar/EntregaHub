export type Project = {
  id: string;
  organization: string;
  organization_name: string;
  title: string;
  description: string;
  created_at: string;
};

export type Page<T> = {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
};
