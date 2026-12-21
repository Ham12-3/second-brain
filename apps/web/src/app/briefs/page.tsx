import { Suspense } from "react";

import { BriefCard } from "@/components/briefs/brief-card";
import { WriteNowButton } from "@/components/briefs/write-now-button";
import { AutoRefresh } from "@/components/inbox/auto-refresh";
import { apiGet } from "@/lib/api-server";
import type { Brief } from "@/lib/briefs";

async function Briefs() {
  const briefs = await apiGet<Brief[]>("/briefs?limit=20");
  return (
    <section className="space-y-4">
      {briefs.length === 0 ? (
        <p className="text-muted-foreground">
          No briefs yet. The first morning brief arrives on the next weekday at 07:30 while the
          worker is running, or write one now.
        </p>
      ) : (
        briefs.map((b) => <BriefCard key={b.id} brief={b} />)
      )}
      <AutoRefresh active intervalMs={15000} />
    </section>
  );
}

export default function BriefsPage() {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-6 py-8">
      <div className="space-y-2">
        <h1 className="text-xl font-semibold tracking-tight">Briefs</h1>
        <p className="text-muted-foreground text-sm">
          Your morning brief (weekdays), weekly review (Sundays) and reminders about promises coming
          due. Each is also sent to Telegram.
        </p>
        <div className="flex flex-wrap gap-2">
          <WriteNowButton kind="morning_brief" />
          <WriteNowButton kind="weekly_review" />
          <WriteNowButton kind="commitment_alert" />
        </div>
      </div>
      <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
        <Briefs />
      </Suspense>
    </main>
  );
}
