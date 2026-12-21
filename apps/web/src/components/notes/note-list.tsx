import Link from "next/link";

import { BUCKET_LABEL, formatDate, type NoteSummary } from "@/lib/library";

export function NoteList({ notes }: { notes: NoteSummary[] }) {
  if (notes.length === 0) return <p className="text-muted-foreground">No notes here.</p>;
  return (
    <ul className="divide-y rounded-md border" aria-label="Notes">
      {notes.map((note) => (
        <li key={note.id} className="space-y-1 p-3">
          <div className="flex items-baseline justify-between gap-3">
            <Link href={`/notes/${note.id}`} className="font-medium hover:underline">
              {note.title}
            </Link>
            <span className="text-muted-foreground shrink-0 text-xs">
              {formatDate(note.occurred_at ?? note.updated_at)}
            </span>
          </div>
          {note.summary ? (
            <p className="text-muted-foreground line-clamp-2 text-sm">{note.summary}</p>
          ) : null}
          <p className="text-muted-foreground text-xs">
            {note.para_bucket ? BUCKET_LABEL[note.para_bucket] : "Unsorted"}
            {note.para_ref ? ` · ${note.para_ref}` : ""}
          </p>
        </li>
      ))}
    </ul>
  );
}
