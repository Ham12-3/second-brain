export type Bucket = "project" | "area" | "resource" | "archive";
export type EntityType = "person" | "project" | "organisation" | "topic" | "area" | "place";

export type NoteSummary = {
  id: string;
  title: string;
  summary: string | null;
  para_bucket: Bucket | null;
  para_ref: string | null;
  source_path: string | null;
  occurred_at: string | null;
  updated_at: string;
};

export type EntityRef = { id: string; name: string; type: EntityType; relation?: string | null };

export type NoteDetail = NoteSummary & {
  body: string;
  revision: number;
  para_locked: boolean;
  organised_at: string | null;
  entities: EntityRef[];
};

export type ParaGroup = { bucket: Bucket | "unsorted"; ref: string | null; count: number };

export type EntitySummary = {
  id: string;
  name: string;
  type: EntityType;
  aliases: string[];
  description: string | null;
  note_count: number;
};

export type Fact = {
  id: string;
  predicate: string;
  value: string;
  valid_from: string | null;
  valid_to: string | null;
  is_current: boolean;
  source_note_id: string | null;
};

export type Commitment = {
  id: string;
  direction: "i_owe" | "owed_to_me";
  counterparty_name: string;
  counterparty_entity_id: string | null;
  description: string;
  due_at: string | null;
  status: "open" | "done" | "cancelled";
  overdue: boolean;
  source_note_id: string | null;
};

export type Task = {
  id: string;
  title: string;
  status: "todo" | "doing" | "done" | "cancelled";
  due_at: string | null;
  note_id: string | null;
  project_entity_id: string | null;
};

export type EntityDetail = EntitySummary & {
  facts: Fact[];
  links: { relation: string; direction: "in" | "out"; entity: EntityRef }[];
  notes: NoteSummary[];
  timeline: { kind: string; title: string; at: string; note_id: string | null }[];
  commitments: Commitment[];
  tasks: Task[];
};

export const BUCKET_LABEL: Record<Bucket | "unsorted", string> = {
  project: "Projects",
  area: "Areas",
  resource: "Resources",
  archive: "Archive",
  unsorted: "Unsorted",
};

export const BUCKET_ORDER: (Bucket | "unsorted")[] = [
  "project",
  "area",
  "resource",
  "archive",
  "unsorted",
];

export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  return new Date(value).toLocaleDateString("en-GB", { dateStyle: "medium" });
}

export function humanise(predicate: string): string {
  const text = predicate.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Group PARA counts into buckets with their projects/areas, in PARA order. */
export function groupPara(groups: ParaGroup[]) {
  return BUCKET_ORDER.map((bucket) => {
    const rows = groups.filter((g) => g.bucket === bucket);
    return {
      bucket,
      total: rows.reduce((n, r) => n + r.count, 0),
      refs: rows
        .filter((r) => r.ref)
        .map((r) => ({ ref: r.ref as string, count: r.count }))
        .sort((a, b) => b.count - a.count || a.ref.localeCompare(b.ref)),
    };
  }).filter((g) => g.total > 0);
}

/** Current facts first; history grouped under the predicate it belongs to. */
export function splitFacts(facts: Fact[]) {
  const current = facts.filter((f) => f.is_current);
  const history = facts.filter((f) => !f.is_current);
  return { current, history };
}
