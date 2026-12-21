import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Approval } from "@/lib/approvals";

import { ApprovalCard } from "./approval-card";

vi.mock("@/app/approvals/actions", () => ({ decide: vi.fn() }));
afterEach(cleanup);

const base: Approval = {
  id: "a1",
  tool_name: "gmail__create_draft",
  risk_level: "external",
  preview: "Create a Gmail draft (not sent) to priya@example.com: 'Status'",
  arguments: { to: "priya@example.com", subject: "Status", body: "Hi" },
  status: "pending",
  run_id: null,
  created_at: "2026-12-21T10:00:00Z",
  expires_at: "2026-12-28T10:00:00Z",
  decided_at: null,
  decided_via: null,
  notified_at: null,
  audit: null,
};

describe("ApprovalCard", () => {
  it("shows exactly what will happen and offers a decision", () => {
    render(<ApprovalCard approval={base} />);
    expect(screen.getByText(/Create a Gmail draft \(not sent\)/)).toBeDefined();
    expect(screen.getByRole("heading", { name: "Gmail · create draft" })).toBeDefined();
    expect(screen.getByText(/"to": "priya@example.com"/)).toBeDefined();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDefined();
    expect(screen.getByRole("button", { name: "Reject" })).toBeDefined();
  });

  it("shows the outcome of decided requests without buttons", () => {
    render(
      <ApprovalCard
        approval={{
          ...base,
          status: "failed",
          decided_via: "telegram",
          audit: {
            id: "x",
            approval_id: "a1",
            tool_name: base.tool_name,
            outcome: "failure",
            result_summary: null,
            error: "Google rejected the request",
            arguments: {},
            executed_at: "2026-12-21T10:01:00Z",
          },
        }}
      />,
    );
    expect(screen.getByText("Error: Google rejected the request")).toBeDefined();
    expect(screen.getByText(/Failed · via telegram/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
});
