import Link from "next/link";
import { Suspense } from "react";

import { NoteEditor } from "@/components/notes/note-editor";
import { apiGet } from "@/lib/api-server";
import { BUCKET_LABEL, formatDate, type NoteDetail } from "@/lib/library";

async function NoteView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const note = await apiGet<NoteDetail>(`/notes/${encodeURIComponent(id)}`);
  return (
    <article className="space-y-5">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">{note.title}</h1>
        <p className="text-muted-foreground text-sm">
          {formatDate(note.occurred_at ?? note.updated_at)}
          {" · "}
          {note.para_bucket ? BUCKET_LABEL[note.para_bucket] : "Unsorted"}
          {note.para_ref ? ` · ${note.para_ref}` : ""}
          {note.para_locked ? " (set by you)" : ""}
          {note.source_path ? ` · ${note.source_path}` : ""}
        </p>
        {note.summary ? <p className="text-muted-foreground italic">{note.summary}</p> : null}
        {note.entities.length ? (
          <ul className="flex flex-wrap gap-2" aria-label="Linked">
            {note.entities.map((e) => (
              <li key={e.id}>
                <Link
                  href={`/entities/${e.id}`}
                  className="bg-muted hover:bg-muted/70 rounded px-2 py-0.5 text-xs"
                >
                  {e.name}
                </Link>
              </li>
            ))}
          </ul>
        ) : null}
      </header>
      <NoteEditor note={note} />
      <pre className="font-sans leading-relaxed whitespace-pre-wrap">{note.body}</pre>
    </article>
  );
}

export default function NotePage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-6 py-8">
      <Link href="/notes" className="text-muted-foreground text-sm hover:underline">
        ← All notes
      </Link>
      <Suspense fallback={<p className="text-muted-foreground">Loading note…</p>}>
        <NoteView params={params} />
      </Suspense>
    </main>
  );
}
