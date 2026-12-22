import Link from "next/link";
import { Suspense } from "react";

import { apiGet } from "@/lib/api-server";
import { agentLabel, type RunDetail, tokens, tokensIn, usd, when } from "@/lib/runs";

async function RunView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const run = await apiGet<RunDetail>(`/runs/${encodeURIComponent(id)}`);
  return (
    <article className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">{agentLabel(run.agent)}</h1>
        <p className="text-muted-foreground text-sm">
          {when(run.started_at)} · {run.channel} · {run.model} · {run.prompt_version} · {run.status}
        </p>
        <p className="text-sm">
          {usd(run.cost_usd)} · {tokens(run.input_tokens)} in, {tokens(run.cache_read_tokens)} read
          from cache, {tokens(run.cache_write_tokens)} written to cache, {tokens(run.output_tokens)}{" "}
          out
          {run.latency_ms != null ? ` · ${(run.latency_ms / 1000).toFixed(1)}s` : ""}
        </p>
      </header>
      {run.error ? (
        <p role="alert" className="text-destructive text-sm">
          {run.error}
        </p>
      ) : null}
      <section className="space-y-2">
        <h2 className="text-sm font-semibold tracking-wide uppercase">Input</h2>
        <pre className="bg-muted rounded p-3 text-sm whitespace-pre-wrap">{run.input}</pre>
      </section>
      {run.steps.length > 0 ? (
        <section className="space-y-2">
          <h2 className="text-sm font-semibold tracking-wide uppercase">Steps</h2>
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-xs">
              <tr>
                <th className="text-left font-normal">#</th>
                <th className="text-left font-normal">Step</th>
                <th className="text-left font-normal">Result</th>
                <th className="text-right font-normal">Tokens</th>
                <th className="text-right font-normal">Time</th>
                <th className="text-right font-normal">Cost</th>
              </tr>
            </thead>
            <tbody>
              {run.steps.map((s) => (
                <tr key={s.ordinal} className="border-t align-top">
                  <td className="py-1 pr-2">{s.ordinal + 1}</td>
                  <td className="pr-2">
                    {s.kind === "tool_call" ? `Tool: ${s.name}` : `Model: ${s.name}`}
                  </td>
                  <td className={s.error ? "text-destructive pr-2" : "text-muted-foreground pr-2"}>
                    {s.error ?? s.summary ?? ""}
                  </td>
                  <td className="text-right tabular-nums">
                    {s.kind === "model_call"
                      ? `${tokens(tokensIn(s))}/${tokens(s.output_tokens)}`
                      : ""}
                  </td>
                  <td className="text-right tabular-nums">
                    {s.latency_ms != null ? `${(s.latency_ms / 1000).toFixed(1)}s` : ""}
                  </td>
                  <td className="text-right tabular-nums">
                    {s.kind === "model_call" ? usd(s.cost_usd) : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : null}
      {run.output ? (
        <section className="space-y-2">
          <h2 className="text-sm font-semibold tracking-wide uppercase">Output</h2>
          <pre className="font-sans text-sm leading-relaxed whitespace-pre-wrap">{run.output}</pre>
        </section>
      ) : null}
    </article>
  );
}

export default function RunPage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <main className="mx-auto w-full max-w-4xl flex-1 space-y-4 px-6 py-8">
      <Link href="/runs" className="text-muted-foreground text-sm hover:underline">
        ← All runs
      </Link>
      <Suspense fallback={<p className="text-muted-foreground">Loading…</p>}>
        <RunView params={params} />
      </Suspense>
    </main>
  );
}
