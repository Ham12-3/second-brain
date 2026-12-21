import Link from "next/link";

import type { DoneEvent } from "@/lib/chat-types";

/** A finished answer: text with numbered citation markers, then the list of sources. */
export function Answer({ done }: { done: Pick<DoneEvent, "segments" | "sources"> }) {
  const byNumber = new Map(done.sources.map((s) => [s.n, s]));
  return (
    <div className="space-y-3">
      <p className="leading-relaxed whitespace-pre-wrap">
        {done.segments.map((segment, i) => (
          <span key={i}>
            {segment.text}
            {segment.sources.map((n) => {
              const source = byNumber.get(n);
              if (!source) return null;
              return (
                <Link
                  key={n}
                  href={`/notes/${source.note_id}`}
                  title={source.cited_texts[0] ?? source.title}
                  className="text-primary ml-0.5 align-super text-xs font-medium hover:underline"
                  aria-label={`Source ${n}: ${source.title}`}
                >
                  [{n}]
                </Link>
              );
            })}
          </span>
        ))}
      </p>
      {done.sources.length > 0 ? (
        <ol aria-label="Sources" className="text-muted-foreground space-y-1 border-t pt-2 text-sm">
          {done.sources.map((source) => (
            <li key={source.n}>
              <span className="font-medium">[{source.n}]</span>{" "}
              <Link href={`/notes/${source.note_id}`} className="hover:underline">
                {source.title}
              </Link>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}
