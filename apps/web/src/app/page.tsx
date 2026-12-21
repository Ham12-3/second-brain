import { Suspense } from "react";

import { HealthStatus } from "@/components/health-status";
import { getHealth } from "@/lib/api";

async function LiveHealth() {
  return <HealthStatus health={await getHealth()} />;
}

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center px-6 py-24">
      <Suspense fallback={<p className="text-muted-foreground">Checking status…</p>}>
        <LiveHealth />
      </Suspense>
    </main>
  );
}
