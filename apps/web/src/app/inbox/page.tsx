import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { AutoRefresh } from "@/components/inbox/auto-refresh";
import { CaptureForm } from "@/components/inbox/capture-form";
import { InboxList } from "@/components/inbox/inbox-list";
import { apiUrl } from "@/lib/api";
import { type InboxItem, isPending } from "@/lib/inbox";
import { getSessionToken } from "@/lib/session";

const FILTERS = [
  { value: "all", label: "All" },
  { value: "failed", label: "Failed" },
  { value: "processing", label: "Processing" },
  { value: "inbox", label: "Queued" },
] as const;

type Filter = (typeof FILTERS)[number]["value"];

async function Items({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const { status } = await searchParams;
  const filter: Filter = FILTERS.some((f) => f.value === status) ? (status as Filter) : "all";
  const token = await getSessionToken();
  if (!token) redirect("/login");
  const res = await fetch(`${apiUrl()}/inbox?status=${filter}&limit=100`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (res.status === 401) redirect("/login");
  if (!res.ok) throw new Error(`Failed to load the inbox (${res.status})`);
  const items = (await res.json()) as InboxItem[];
  return (
    <div className="space-y-3">
      <nav className="flex gap-3 text-sm" aria-label="Filter">
        {FILTERS.map((f) => (
          <Link
            key={f.value}
            href={f.value === "all" ? "/inbox" : `/inbox?status=${f.value}`}
            aria-current={f.value === filter ? "page" : undefined}
            className={
              f.value === filter
                ? "font-medium underline"
                : "text-muted-foreground hover:text-foreground"
            }
          >
            {f.label}
          </Link>
        ))}
      </nav>
      <InboxList items={items} />
      <AutoRefresh active={isPending(items)} />
    </div>
  );
}

export default function InboxPage({
  searchParams,
}: {
  searchParams: Promise<{ status?: string }>;
}) {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-6 py-8">
      <h1 className="text-xl font-semibold tracking-tight">Inbox</h1>
      <CaptureForm />
      <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
        <Items searchParams={searchParams} />
      </Suspense>
    </main>
  );
}
