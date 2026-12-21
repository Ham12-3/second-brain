import type { Segment, Source } from "@/lib/chat-types";

export type BriefKind = "morning_brief" | "weekly_review" | "commitment_alert";

export type Brief = {
  id: string;
  kind: BriefKind;
  period: string;
  title: string;
  status: "ready" | "failed";
  body: string;
  segments: Segment[];
  sources: Source[];
  error: string | null;
  cost_usd: string;
  conversation_id: string | null;
  scheduled_for: string | null;
  created_at: string;
  updated_at: string;
  delivered_at: string | null;
};

export const KIND_LABEL: Record<BriefKind, string> = {
  morning_brief: "Morning brief",
  weekly_review: "Weekly review",
  commitment_alert: "Promise check",
};
