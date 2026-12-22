import Link from "next/link";

import { agentLabel, type Run, tokens, tokensIn, usd, when } from "@/lib/runs";

export function RunsTable({ runs }: { runs: Run[] }) {
  if (runs.length === 0) return <p className="text-muted-foreground">No runs yet.</p>;
  return (
    <table className="w-full text-sm">
      <thead className="text-muted-foreground text-xs">
        <tr>
          <th className="text-left font-normal">When</th>
          <th className="text-left font-normal">Agent</th>
          <th className="text-left font-normal">Input</th>
          <th className="text-right font-normal">Tokens</th>
          <th className="text-right font-normal">Time</th>
          <th className="text-right font-normal">Cost</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => (
          <tr key={r.id} className="border-t align-top">
            <td className="py-1.5 pr-2 whitespace-nowrap">
              <Link href={`/runs/${r.id}`} className="hover:underline">
                {when(r.started_at)}
              </Link>
            </td>
            <td className="pr-2 whitespace-nowrap">
              {agentLabel(r.agent)}
              {r.status !== "succeeded" ? (
                <span
                  className={r.status === "failed" ? "text-destructive ml-1" : "ml-1"}
                  aria-label={`status ${r.status}`}
                >
                  ({r.status})
                </span>
              ) : null}
            </td>
            <td className="text-muted-foreground max-w-xs truncate pr-2" title={r.input}>
              {r.input}
            </td>
            <td className="text-right whitespace-nowrap tabular-nums">
              {tokens(tokensIn(r))}/{tokens(r.output_tokens)}
            </td>
            <td className="text-right whitespace-nowrap tabular-nums">
              {r.latency_ms != null ? `${(r.latency_ms / 1000).toFixed(1)}s` : "–"}
            </td>
            <td className="text-right tabular-nums">{usd(r.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
