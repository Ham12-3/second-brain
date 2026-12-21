import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Brief } from "@/lib/briefs";

import { BriefCard } from "./brief-card";

afterEach(cleanup);

const base: Brief = {
  id: "b1",
  kind: "morning_brief",
  period: "2026-12-21",
  title: "Morning brief · Mon 21 Dec",
  status: "ready",
  body: "Promises:\n- Send Priya the DPIA summary",
  segments: [
    { text: "Promises:\n- Send Priya the DPIA summary", sources: [1] },
    { text: "\n- Nothing else today", sources: [] },
  ],
  sources: [{ n: 1, note_id: "n1", title: "Atlas steering", cited_texts: ["DPIA"] }],
  error: null,
  cost_usd: "0.03",
  conversation_id: "c1",
  scheduled_for: "2026-12-21T07:30:00Z",
  created_at: "2026-12-21T07:30:40Z",
  updated_at: "2026-12-21T07:30:40Z",
  delivered_at: "2026-12-21T07:31:00Z",
};

describe("BriefCard", () => {
  it("renders the brief with citations linking to notes", () => {
    render(<BriefCard brief={base} />);
    expect(screen.getByRole("heading", { name: base.title })).toBeDefined();
    expect(screen.getByText(/Send Priya the DPIA summary/)).toBeDefined();
    const cite = screen.getByRole("link", { name: "Source 1: Atlas steering" });
    expect(cite.getAttribute("href")).toBe("/notes/n1");
    expect(screen.getByText(/sent to Telegram/)).toBeDefined();
  });

  it("explains a failed brief instead of showing an empty one", () => {
    render(<BriefCard brief={{ ...base, status: "failed", error: "Claude is overloaded" }} />);
    expect(screen.getByRole("alert").textContent).toContain("Claude is overloaded");
    expect(screen.queryByRole("link")).toBeNull();
  });
});
