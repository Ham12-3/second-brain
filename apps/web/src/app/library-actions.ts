"use server";

import { refresh } from "next/cache";

import { apiSend } from "@/lib/api-server";

export type EditState = { error: string | null; message: string | null };

export async function updateNote(
  noteId: string,
  _: EditState,
  formData: FormData,
): Promise<EditState> {
  const bucket = String(formData.get("para_bucket") ?? "");
  const payload: Record<string, string> = {
    title: String(formData.get("title") ?? ""),
    body: String(formData.get("body") ?? ""),
  };
  if (bucket) payload.para_bucket = bucket;
  if (formData.has("para_ref")) payload.para_ref = String(formData.get("para_ref") ?? "");
  const result = await apiSend("PATCH", `/notes/${encodeURIComponent(noteId)}`, payload);
  if (!result.ok) return { error: result.error, message: null };
  refresh();
  return { error: null, message: "Saved. Search and links update in a few seconds." };
}

export async function setCommitmentStatus(id: string, status: "done" | "cancelled" | "open") {
  const result = await apiSend("PATCH", `/commitments/${encodeURIComponent(id)}`, { status });
  if (result.ok) refresh();
  return result.ok ? null : result.error;
}

export async function setTaskStatus(id: string, status: "done" | "todo" | "cancelled") {
  const result = await apiSend("PATCH", `/tasks/${encodeURIComponent(id)}`, { status });
  if (result.ok) refresh();
  return result.ok ? null : result.error;
}
