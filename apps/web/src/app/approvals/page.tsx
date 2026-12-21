import { Suspense } from "react";

import { ApprovalCard } from "@/components/approvals/approval-card";
import { AutoRefresh } from "@/components/inbox/auto-refresh";
import { apiGet } from "@/lib/api-server";
import type { Approval } from "@/lib/approvals";

async function Pending() {
  const approvals = await apiGet<Approval[]>("/approvals?status=pending");
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold tracking-wide uppercase">Waiting for you</h2>
      {approvals.length === 0 ? (
        <p className="text-muted-foreground">Nothing needs your approval.</p>
      ) : (
        approvals.map((a) => <ApprovalCard key={a.id} approval={a} />)
      )}
      <AutoRefresh active intervalMs={10000} />
    </section>
  );
}

async function History() {
  const approvals = (await apiGet<Approval[]>("/approvals?status=all&limit=30")).filter(
    (a) => a.status !== "pending",
  );
  if (approvals.length === 0) return null;
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold tracking-wide uppercase">Recent decisions</h2>
      {approvals.map((a) => (
        <ApprovalCard key={a.id} approval={a} />
      ))}
    </section>
  );
}

export default function ApprovalsPage() {
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 space-y-8 px-6 py-8">
      <div className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">Approvals</h1>
        <p className="text-muted-foreground text-sm">
          Anything that would change something outside BrainOS waits here until you decide.
        </p>
      </div>
      <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
        <Pending />
      </Suspense>
      <Suspense fallback={null}>
        <History />
      </Suspense>
    </main>
  );
}
