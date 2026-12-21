"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { apiUrl } from "@/lib/api";
import { SESSION_COOKIE } from "@/lib/session";

export type LoginState = { error: string | null };

export async function login(_: LoginState, formData: FormData): Promise<LoginState> {
  const password = String(formData.get("password") ?? "");
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
      cache: "no-store",
    });
  } catch {
    return { error: "Can't reach the API. Is it running?" };
  }
  if (res.status === 401) return { error: "Wrong password." };
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: string };
    return { error: body.detail ?? `Login failed (${res.status}).` };
  }
  const { token, expires_at } = (await res.json()) as { token: string; expires_at: number };
  (await cookies()).set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    expires: new Date(expires_at * 1000),
  });
  redirect("/chat");
}

export async function logout(): Promise<void> {
  (await cookies()).delete(SESSION_COOKIE);
  redirect("/login");
}
