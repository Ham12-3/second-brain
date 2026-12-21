import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { Suspense } from "react";

import { apiUrl } from "@/lib/api";
import { getSessionToken } from "@/lib/session";

type Note = {
  id: string;
  title: string;
  body: string;
  summary: string | null;
  source_path: string | null;
  occurred_at: string | null;
  updated_at: string;
};

async function NoteView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const token = await getSessionToken();
  if (!token) redirect("/login");
  const res = await fetch(`${apiUrl()}/notes/${encodeURIComponent(id)}`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (res.status === 401) redirect("/login");
  if (res.status === 404 || res.status === 422) notFound();
  if (!res.ok) throw new Error(`Failed to load note (${res.status})`);
  const note = (await res.json()) as Note;
  const date = note.occurred_at ?? note.updated_at;

  return (
    <article className="space-y-4">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">{note.title}</h1>
        <p className="text-muted-foreground text-sm">
          {new Date(date).toLocaleDateString("en-GB", { dateStyle: "long" })}
          {note.source_path ? ` · ${note.source_path}` : ""}
        </p>
        {note.summary ? <p className="text-muted-foreground italic">{note.summary}</p> : null}
      </header>
      <pre className="font-sans leading-relaxed whitespace-pre-wrap">{note.body}</pre>
    </article>
  );
}

export default function NotePage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-6 py-8">
      <Link href="/chat" className="text-muted-foreground text-sm hover:underline">
        ← Back to chat
      </Link>
      <Suspense fallback={<p className="text-muted-foreground">Loading note…</p>}>
        <NoteView params={params} />
      </Suspense>
    </main>
  );
}
