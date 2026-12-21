import Link from "next/link";
import { Suspense } from "react";

import { Facts } from "@/components/entities/facts";
import { DoneButton } from "@/components/entities/status-button";
import { apiGet } from "@/lib/api-server";
import { type EntityDetail, formatDate } from "@/lib/library";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold tracking-wide uppercase">{title}</h2>
      {children}
    </section>
  );
}

async function EntityView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const e = await apiGet<EntityDetail>(`/entities/${encodeURIComponent(id)}`);
  const open = e.commitments.filter((c) => c.status === "open");
  const openTasks = e.tasks.filter((t) => t.status === "todo" || t.status === "doing");
  return (
    <article className="space-y-8">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">{e.name}</h1>
        <p className="text-muted-foreground text-sm">
          {e.type}
          {e.aliases.length ? ` · also ${e.aliases.join(", ")}` : ""}
        </p>
        {e.description ? <p>{e.description}</p> : null}
      </header>

      <Section title="Facts">
        <Facts facts={e.facts} />
      </Section>

      {e.links.length ? (
        <Section title="Related">
          <ul className="space-y-1 text-sm">
            {e.links.map((l, i) => (
              <li key={i}>
                {l.direction === "out" ? `${e.name} ` : ""}
                {l.direction === "in" ? (
                  <Link href={`/entities/${l.entity.id}`} className="hover:underline">
                    {l.entity.name}
                  </Link>
                ) : null}
                <span className="text-muted-foreground"> {l.relation.replace(/_/g, " ")} </span>
                {l.direction === "out" ? (
                  <Link href={`/entities/${l.entity.id}`} className="hover:underline">
                    {l.entity.name}
                  </Link>
                ) : (
                  e.name
                )}
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {open.length ? (
        <Section title="Open promises">
          <ul className="space-y-2 text-sm">
            {open.map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-3">
                <span>
                  {c.direction === "i_owe"
                    ? `You owe ${c.counterparty_name}: `
                    : `${c.counterparty_name} owes you: `}
                  {c.description}
                  {c.due_at ? (
                    <span className={c.overdue ? "text-destructive" : "text-muted-foreground"}>
                      {" "}
                      · due {formatDate(c.due_at)}
                      {c.overdue ? " (overdue)" : ""}
                    </span>
                  ) : null}
                </span>
                <DoneButton kind="commitment" id={c.id} />
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {openTasks.length ? (
        <Section title="Tasks">
          <ul className="space-y-2 text-sm">
            {openTasks.map((t) => (
              <li key={t.id} className="flex items-center justify-between gap-3">
                <span>
                  {t.title}
                  {t.due_at ? (
                    <span className="text-muted-foreground"> · due {formatDate(t.due_at)}</span>
                  ) : null}
                </span>
                <DoneButton kind="task" id={t.id} />
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      <Section title={`Notes (${e.notes.length})`}>
        {e.notes.length ? (
          <ul className="space-y-1 text-sm" aria-label="Notes">
            {e.notes.map((n) => (
              <li key={n.id}>
                <Link href={`/notes/${n.id}`} className="hover:underline">
                  {n.title}
                </Link>
                {n.occurred_at ? (
                  <span className="text-muted-foreground"> · {formatDate(n.occurred_at)}</span>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground text-sm">No notes yet.</p>
        )}
      </Section>

      <Section title="Timeline">
        {e.timeline.length ? (
          <ol className="space-y-1 text-sm" aria-label="Timeline">
            {e.timeline.map((t, i) => (
              <li key={i}>
                <span className="text-muted-foreground inline-block w-28">{formatDate(t.at)}</span>
                {t.note_id ? (
                  <Link href={`/notes/${t.note_id}`} className="hover:underline">
                    {t.title}
                  </Link>
                ) : (
                  t.title
                )}
                {t.kind !== "note" ? (
                  <span className="text-muted-foreground"> ({t.kind})</span>
                ) : null}
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-muted-foreground text-sm">Nothing yet.</p>
        )}
      </Section>
    </article>
  );
}

export default function EntityPage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-6 py-8">
      <Link href="/entities" className="text-muted-foreground text-sm hover:underline">
        ← People, projects and more
      </Link>
      <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
        <EntityView params={params} />
      </Suspense>
    </main>
  );
}
