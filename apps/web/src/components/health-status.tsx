import type { Health } from "@/lib/api";

export function HealthStatus({ health }: { health: Health | null }) {
  if (health === null) {
    return (
      <section aria-label="System status" className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Second brain</h1>
        <p className="text-destructive">API unreachable. Is the backend running on port 8000?</p>
      </section>
    );
  }

  const healthy = health.status === "ok";
  return (
    <section aria-label="System status" className="space-y-2">
      <h1 className="text-2xl font-semibold tracking-tight">{health.app}</h1>
      <p className="text-muted-foreground text-sm">v{health.version}</p>
      <p className={healthy ? "text-emerald-600" : "text-amber-600"}>
        {healthy ? "All systems ok" : `Degraded: database ${health.database}`}
      </p>
    </section>
  );
}
