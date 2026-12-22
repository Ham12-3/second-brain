import { agentLabel, type Costs, tokens, tokensIn, usd } from "@/lib/runs";

/** Spend over the period: total, a bar per day, and a table by agent and by model. */
export function CostSummary({ costs }: { costs: Costs }) {
  const max = Math.max(...costs.by_day.map((d) => Number(d.cost_usd)), 0);
  return (
    <section className="space-y-4" aria-label="Costs">
      <p className="text-sm">
        <span className="text-2xl font-semibold">{usd(costs.total_usd)}</span>{" "}
        <span className="text-muted-foreground">
          over the last {costs.days} days, {costs.runs} runs
        </span>
      </p>
      {costs.by_day.length > 0 ? (
        <ol
          className="flex h-24 items-end gap-0.5 border-b"
          aria-label="Cost per day"
          title="Cost per day"
        >
          {costs.by_day.map((d) => (
            <li
              key={d.day}
              className="bg-primary/70 min-w-1 flex-1 rounded-t-sm"
              style={{ height: `${max > 0 ? Math.max((Number(d.cost_usd) / max) * 100, 2) : 2}%` }}
              title={`${d.day}: ${usd(d.cost_usd)}, ${d.runs} runs`}
              aria-label={`${d.day}: ${usd(d.cost_usd)}`}
            />
          ))}
        </ol>
      ) : null}
      <div className="grid gap-6 sm:grid-cols-2">
        <CostTable title="By agent" rows={costs.by_agent} label={agentLabel} />
        <CostTable title="By model" rows={costs.by_model} label={(n) => n} />
      </div>
    </section>
  );
}

function CostTable({
  title,
  rows,
  label,
}: {
  title: string;
  rows: Costs["by_agent"];
  label: (name: string) => string;
}) {
  return (
    <table className="w-full text-sm">
      <caption className="mb-1 text-left text-xs font-semibold tracking-wide uppercase">
        {title}
      </caption>
      <thead className="text-muted-foreground text-xs">
        <tr>
          <th className="text-left font-normal">Name</th>
          <th className="text-right font-normal">Runs</th>
          <th className="text-right font-normal">Tokens in/out</th>
          <th className="text-right font-normal">Cost</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name} className="border-t">
            <td className="py-1">{label(r.name)}</td>
            <td className="text-right tabular-nums">{r.runs}</td>
            <td className="text-right tabular-nums">
              {tokens(tokensIn(r))}/{tokens(r.output_tokens)}
            </td>
            <td className="text-right tabular-nums">{usd(r.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
