import Link from "next/link";
import { Suspense } from "react";

import { NoteList } from "@/components/notes/note-list";
import { apiGet } from "@/lib/api-server";
import { BUCKET_LABEL, groupPara, type NoteSummary, type ParaGroup } from "@/lib/library";

type Search = { bucket?: string; ref?: string; q?: string };

function href(params: Search): string {
  const qs = new URLSearchParams(
    Object.entries(params).filter(([, v]) => v) as [string, string][],
  ).toString();
  return qs ? `/notes?${qs}` : "/notes";
}

async function Sidebar({ searchParams }: { searchParams: Promise<Search> }) {
  const { bucket, ref } = await searchParams;
  const groups = groupPara(await apiGet<ParaGroup[]>("/para"));
  const active = (b?: string, r?: string) => b === bucket && (r ?? "") === (ref ?? "");
  return (
    <nav aria-label="PARA" className="space-y-3 text-sm">
      <Link href="/notes" className={active() ? "font-medium" : "text-muted-foreground"}>
        All notes
      </Link>
      {groups.map((g) => (
        <div key={g.bucket} className="space-y-1">
          <Link
            href={href({ bucket: g.bucket })}
            className={active(g.bucket) ? "font-medium" : "text-muted-foreground"}
          >
            {BUCKET_LABEL[g.bucket]} ({g.total})
          </Link>
          <ul className="space-y-0.5 pl-3">
            {g.refs.map((r) => (
              <li key={r.ref}>
                <Link
                  href={href({ bucket: g.bucket, ref: r.ref })}
                  className={
                    active(g.bucket, r.ref)
                      ? "font-medium"
                      : "text-muted-foreground hover:text-foreground"
                  }
                >
                  {r.ref} ({r.count})
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}

async function Results({ searchParams }: { searchParams: Promise<Search> }) {
  const params = await searchParams;
  const qs = new URLSearchParams({ limit: "100" });
  if (params.bucket) qs.set("bucket", params.bucket);
  if (params.ref) qs.set("ref", params.ref);
  if (params.q) qs.set("q", params.q);
  const notes = await apiGet<NoteSummary[]>(`/notes?${qs.toString()}`);
  return <NoteList notes={notes} />;
}

async function SearchBox({ searchParams }: { searchParams: Promise<Search> }) {
  const { q, bucket, ref } = await searchParams;
  return (
    <form action="/notes" className="flex gap-2" role="search">
      {bucket ? <input type="hidden" name="bucket" value={bucket} /> : null}
      {ref ? <input type="hidden" name="ref" value={ref} /> : null}
      <input
        name="q"
        defaultValue={q ?? ""}
        placeholder="Search notes"
        aria-label="Search notes"
        className="border-input bg-background flex-1 rounded-md border px-3 py-2 text-sm"
      />
    </form>
  );
}

export default function NotesPage({ searchParams }: { searchParams: Promise<Search> }) {
  return (
    <main className="mx-auto grid w-full max-w-5xl flex-1 gap-8 px-6 py-8 md:grid-cols-[14rem_1fr]">
      <Suspense fallback={null}>
        <Sidebar searchParams={searchParams} />
      </Suspense>
      <section className="space-y-4">
        <h1 className="text-xl font-semibold tracking-tight">Notes</h1>
        <Suspense fallback={null}>
          <SearchBox searchParams={searchParams} />
        </Suspense>
        <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
          <Results searchParams={searchParams} />
        </Suspense>
      </section>
    </main>
  );
}
