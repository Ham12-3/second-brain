"use server";

import { refresh } from "next/cache";
import { redirect } from "next/navigation";

import { apiUrl } from "@/lib/api";
import { getSessionToken } from "@/lib/session";

async function authHeaders(): Promise<Record<string, string>> {
  const token = await getSessionToken();
  if (!token) redirect("/login");
  return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
}

async function detail(res: Response): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return typeof body.detail === "string" ? body.detail : `Request failed (${res.status}).`;
}

export type ActionState = { error: string | null; message: string | null };

export async function retryItem(itemId: string): Promise<ActionState> {
  const res = await fetch(`${apiUrl()}/inbox/${encodeURIComponent(itemId)}/retry`, {
    method: "POST",
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (res.status === 401) redirect("/login");
  if (!res.ok) return { error: await detail(res), message: null };
  refresh();
  return { error: null, message: "Queued again." };
}

export async function captureNote(_: ActionState, formData: FormData): Promise<ActionState> {
  const text = String(formData.get("text") ?? "").trim();
  if (!text) return { error: "Write something first.", message: null };
  const res = await fetch(`${apiUrl()}/capture/text`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ text, kind: "manual" }),
    cache: "no-store",
  });
  if (res.status === 401) redirect("/login");
  if (!res.ok) return { error: await detail(res), message: null };
  const body = (await res.json()) as { created: boolean };
  refresh();
  return { error: null, message: body.created ? "Saved." : "Already saved." };
}
