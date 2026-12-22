import { Suspense } from "react";

import { CostSummary } from "@/components/runs/cost-summary";
import { RunsTable } from "@/components/runs/runs-table";
import { apiGet } from "@/lib/api-server";
import type { Costs, Run } from "@/lib/runs";

async function Spend() {
  return <CostSummary costs={await apiGet<Costs>("/runs/costs?days=30")} />;
}

async function Recent() {
  return <RunsTable runs={await apiGet<Run[]>("/runs?limit=100")} />;
}

export default function RunsPage() {
  return (
    <main className="mx-auto w-full max-w-5xl flex-1 space-y-8 px-6 py-8">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">Runs</h1>
        <p className="text-muted-foreground text-sm">
          Every model call BrainOS makes: chat answers, briefs, and the background work of filing
          your notes. Costs are estimates from list prices.
        </p>
      </div>
      <Suspense fallback={<p className="text-muted-foreground">Loading costs…</p>}>
        <Spend />
      </Suspense>
      <section className="space-y-3">
        <h2 className="text-sm font-semibold tracking-wide uppercase">Recent runs</h2>
        <Suspense fallback={<p className="text-muted-foreground">Loading runs…</p>}>
          <Recent />
        </Suspense>
      </section>
    </main>
  );
}
