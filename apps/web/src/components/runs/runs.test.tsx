import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Costs, Run } from "@/lib/runs";
import { usd } from "@/lib/runs";

import { CostSummary } from "./cost-summary";
import { RunsTable } from "./runs-table";

afterEach(cleanup);

const run: Run = {
  id: "r1",
  agent: "morning_brief",
  channel: "job",
  model: "claude-opus-5-5",
  prompt_version: "brief.v1+abc",
  status: "failed",
  input: "Write my morning brief",
  error: "overloaded",
  input_tokens: 12000,
  output_tokens: 800,
  cache_read_tokens: 3000,
  cache_write_tokens: 1000,
  cost_usd: "0.052300",
  latency_ms: 13400,
  started_at: "2026-12-21T07:30:00Z",
  conversation_id: null,
};

const costs: Costs = {
  days: 30,
  timezone: "Europe/London",
  total_usd: "1.234500",
  runs: 42,
  by_day: [
    { day: "2026-12-20", runs: 2, cost_usd: "0.100000" },
    { day: "2026-12-21", runs: 40, cost_usd: "1.134500" },
  ],
  by_agent: [
    {
      name: "enrich",
      runs: 40,
      input_tokens: 900000,
      output_tokens: 20000,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      cost_usd: "0.100000",
    },
  ],
  by_model: [
    {
      name: "claude-haiku-5-5",
      runs: 40,
      input_tokens: 900000,
      output_tokens: 20000,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      cost_usd: "0.100000",
    },
  ],
};

describe("runs", () => {
  it("formats small and large amounts readably", () => {
    expect(usd("0")).toBe("$0");
    expect(usd("0.0023")).toBe("$0.0023");
    expect(usd("1.2345")).toBe("$1.23");
  });

  it("lists runs with agent names, status, tokens, time and cost", () => {
    render(<RunsTable runs={[run]} />);
    expect(screen.getByText("Morning brief")).toBeDefined();
    expect(screen.getByLabelText("status failed")).toBeDefined();
    expect(screen.getByText("16.0k/800")).toBeDefined(); // input + cache reads + writes
    expect(screen.getByText("13.4s")).toBeDefined();
    expect(screen.getByText("$0.05")).toBeDefined();
    expect(screen.getByRole("link").getAttribute("href")).toBe("/runs/r1");
  });

  it("summarises spend by day, agent and model", () => {
    render(<CostSummary costs={costs} />);
    expect(screen.getByText("$1.23")).toBeDefined();
    expect(screen.getByText(/42 runs/)).toBeDefined();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("Search terms")).toBeDefined();
    expect(screen.getByText("claude-haiku-5-5")).toBeDefined();
    expect(screen.getAllByText("900.0k/20.0k")).toHaveLength(2);
  });
});
