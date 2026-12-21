import Link from "next/link";
import { Suspense } from "react";

import { apiGet } from "@/lib/api-server";
import type { EntitySummary, EntityType } from "@/lib/library";

const TYPES: { value: EntityType | ""; label: string }[] = [
  { value: "", label: "All" },
  { value: "person", label: "People" },
  { value: "project", label: "Projects" },
  { value: "organisation", label: "Organisations" },
  { value: "area", label: "Areas" },
  { value: "topic", label: "Topics" },
  { value: "place", label: "Places" },
];

type Search = { type?: string; q?: string };

async function EntityList({ searchParams }: { searchParams: Promise<Search> }) {
  const { type, q } = await searchParams;
  const qs = new URLSearchParams();
  if (type) qs.set("type", type);
  if (q) qs.set("q", q);
  const entities = await apiGet<EntitySummary[]>(`/entities?${qs.toString()}`);
  return (
    <div className="space-y-4">
      <nav className="flex flex-wrap gap-3 text-sm" aria-label="Entity type">
        {TYPES.map((t) => (
          <Link
            key={t.value}
            href={t.value ? `/entities?type=${t.value}` : "/entities"}
            aria-current={(type ?? "") === t.value ? "page" : undefined}
            className={
              (type ?? "") === t.value
                ? "font-medium underline"
                : "text-muted-foreground hover:text-foreground"
            }
          >
            {t.label}
          </Link>
        ))}
      </nav>
      <form action="/entities" role="search">
        {type ? <input type="hidden" name="type" value={type} /> : null}
        <input
          name="q"
          defaultValue={q ?? ""}
          placeholder="Find a person, project…"
          aria-label="Find an entity"
          className="border-input bg-background w-full rounded-md border px-3 py-2 text-sm"
        />
      </form>
      {entities.length === 0 ? (
        <p className="text-muted-foreground">
          Nothing yet. Entities appear as notes are organised.
        </p>
      ) : (
        <ul className="divide-y rounded-md border" aria-label="Entities">
          {entities.map((e) => (
            <li key={e.id} className="flex items-baseline justify-between gap-3 p-3">
              <div className="min-w-0">
                <Link href={`/entities/${e.id}`} className="font-medium hover:underline">
                  {e.name}
                </Link>{" "}
                <span className="text-muted-foreground text-xs">{e.type}</span>
                {e.description ? (
                  <p className="text-muted-foreground truncate text-sm">{e.description}</p>
                ) : null}
              </div>
              <span className="text-muted-foreground shrink-0 text-xs">
                {e.note_count} {e.note_count === 1 ? "note" : "notes"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function EntitiesPage({ searchParams }: { searchParams: Promise<Search> }) {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-6 py-8">
      <h1 className="text-xl font-semibold tracking-tight">People, projects and more</h1>
      <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
        <EntityList searchParams={searchParams} />
      </Suspense>
    </main>
  );
}
