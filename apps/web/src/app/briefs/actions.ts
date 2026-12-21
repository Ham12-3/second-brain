"use server";

import { refresh } from "next/cache";

import { apiSend } from "@/lib/api-server";
import type { BriefKind } from "@/lib/briefs";

export async function writeNow(kind: BriefKind): Promise<{ error: string | null }> {
  const result = await apiSend("POST", "/briefs/run", { kind });
  refresh();
  return { error: result.ok ? null : result.error };
}
