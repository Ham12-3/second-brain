"use server";

import { refresh } from "next/cache";

import { apiSend } from "@/lib/api-server";

export type DecisionResult = { error: string | null; message: string | null };

export async function decide(id: string, approve: boolean): Promise<DecisionResult> {
  const path = `/approvals/${encodeURIComponent(id)}/${approve ? "approve" : "reject"}`;
  const result = await apiSend("POST", path, { via: "web" });
  refresh();
  if (!result.ok) return { error: result.error, message: null };
  const data = result.data as { status: string; audit: { error: string | null } | null };
  if (data.status === "failed")
    return { error: data.audit?.error ?? "The action failed.", message: null };
  return { error: null, message: approve ? "Done." : "Rejected." };
}
