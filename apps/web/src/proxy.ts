import { NextResponse, type NextRequest } from "next/server";

import { SESSION_COOKIE } from "@/lib/session-cookie";

// Optimistic check only: the API verifies the token on every request.
export function proxy(request: NextRequest) {
  if (!request.cookies.get(SESSION_COOKIE)?.value) {
    return NextResponse.redirect(new URL("/login", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: [
    "/chat/:path*",
    "/notes/:path*",
    "/inbox/:path*",
    "/entities/:path*",
    "/approvals/:path*",
    "/briefs/:path*",
    "/runs/:path*",
  ],
};
