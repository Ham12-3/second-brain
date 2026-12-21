import { apiUrl } from "@/lib/api";
import { getSessionToken } from "@/lib/session";

/**
 * Same-origin proxy to the API's SSE stream. The session token stays in an httpOnly
 * cookie and is added here, so browser JavaScript never sees it.
 */
export async function POST(request: Request) {
  const token = await getSessionToken();
  if (!token) return Response.json({ detail: "Not signed in" }, { status: 401 });

  const upstream = await fetch(`${apiUrl()}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: await request.text(),
    signal: request.signal,
  });
  if (!upstream.ok || !upstream.body) {
    const detail = await upstream.text();
    return new Response(detail, {
      status: upstream.status,
      headers: { "Content-Type": upstream.headers.get("content-type") ?? "application/json" },
    });
  }
  return new Response(upstream.body, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
    },
  });
}
