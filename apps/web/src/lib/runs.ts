export type RunStatus = "running" | "succeeded" | "failed";

export type Run = {
  id: string;
  agent: string;
  channel: string;
  model: string;
  prompt_version: string;
  status: RunStatus;
  input: string;
  error: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: string;
  latency_ms: number | null;
  started_at: string;
  conversation_id: string | null;
};

export type Step = {
  ordinal: number;
  kind: "model_call" | "tool_call";
  name: string;
  summary: string | null;
  error: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: string;
  latency_ms: number | null;
};

export type RunDetail = Run & { output: string | null; steps: Step[] };

export type GroupCost = {
  name: string;
  runs: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: string;
};

export type Costs = {
  days: number;
  timezone: string;
  total_usd: string;
  runs: number;
  by_day: { day: string; runs: number; cost_usd: string }[];
  by_agent: GroupCost[];
  by_model: GroupCost[];
};

/** Plain-English names for the agents that make model calls. */
export const AGENT_LABEL: Record<string, string> = {
  orchestrator: "Chat answers",
  morning_brief: "Morning brief",
  weekly_review: "Weekly review",
  summarise: "Summaries",
  enrich: "Search terms",
  organise: "Organiser",
  fetch_url: "Reading links",
  read_pdf: "Reading PDFs",
};

export const agentLabel = (agent: string) => AGENT_LABEL[agent] ?? agent;

export function usd(value: string | number): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (n === 0) return "$0";
  if (n < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

/** Everything the model read: fresh input, cache reads and cache writes. */
export function tokensIn(r: {
  input_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
}): number {
  return r.input_tokens + r.cache_read_tokens + r.cache_write_tokens;
}

export function tokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

export function when(value: string): string {
  return new Date(value).toLocaleString("en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Europe/London",
  });
}
