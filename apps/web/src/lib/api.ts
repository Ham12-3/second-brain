/**
 * Server-side client for the BrainOS FastAPI backend.
 * The product name is not configured here: it comes from the API (APP_NAME in .env).
 */

import { cacheLife } from "next/cache";

export type Health = {
  status: "ok" | "degraded";
  app: string;
  version: string;
  database: "ok" | "unavailable";
};

export function apiUrl(): string {
  return process.env.BRAINOS_API_URL ?? "http://localhost:8000";
}

/** Live health check. Never cached: render it inside <Suspense>. */
export async function getHealth(): Promise<Health | null> {
  try {
    const res = await fetch(`${apiUrl()}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(2000),
    });
    if (!res.ok) return null;
    return (await res.json()) as Health;
  } catch {
    return null;
  }
}

/**
 * The product name, cached for a few minutes. Used for page metadata so the route can
 * still be prerendered (Cache Components).
 */
export async function getAppName(): Promise<string | null> {
  "use cache";
  cacheLife("minutes");
  try {
    const res = await fetch(`${apiUrl()}/health`, { signal: AbortSignal.timeout(2000) });
    if (!res.ok) return null;
    return ((await res.json()) as Health).app;
  } catch {
    return null;
  }
}
