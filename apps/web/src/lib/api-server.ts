import "server-only";

import { notFound, redirect } from "next/navigation";

import { apiUrl } from "./api";
import { getSessionToken } from "./session";

async function authHeaders(): Promise<Record<string, string>> {
  const token = await getSessionToken();
  if (!token) redirect("/login");
  return { Authorization: `Bearer ${token}` };
}

/** GET from the API as the signed-in user. 401 -> login, 404 -> not-found page. */
export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(`${apiUrl()}${path}`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (res.status === 401) redirect("/login");
  if (res.status === 404 || res.status === 422) notFound();
  if (!res.ok) throw new Error(`API ${path} failed (${res.status})`);
  return (await res.json()) as T;
}

/** POST/PATCH to the API. Returns an error message for the UI instead of throwing. */
export async function apiSend(
  method: "POST" | "PATCH",
  path: string,
  body?: unknown,
): Promise<{ ok: true; data: unknown } | { ok: false; error: string }> {
  const res = await fetch(`${apiUrl()}${path}`, {
    method,
    headers: { ...(await authHeaders()), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (res.status === 401) redirect("/login");
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: unknown };
    return {
      ok: false,
      error: typeof data.detail === "string" ? data.detail : `Request failed (${res.status}).`,
    };
  }
  return { ok: true, data: await res.json() };
}
